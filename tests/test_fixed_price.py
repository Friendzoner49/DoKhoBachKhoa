"""Pre-order dishes (20/11/2026, profit rule 29/11/2026): the owner sets the
SALE price (products.fixed_price), which every customer pays. A dish has no
cost price: its profit is typed per invoice (invoices.dish_profit)."""

import sqlite3

import pytest

from shop.core.channel_announce import build_caption
from shop.core.customers import add_customer
from shop.core.invoices import (
    add_custom_line,
    add_line,
    create_invoice,
    finalize_invoice,
    get_invoice,
    invoice_profit,
    invoices_missing_dish_profit,
    set_dish_profit,
    update_line,
)
from shop.core.summary import customer_debt, total_profit
from shop.db.migrate import connect, migrate
from shop.core.online_orders import (
    batch_shortage_report,
    close_batch,
    convert_to_invoice,
    list_online_orders,
    sync_from_bot,
)
from shop.core.pricing import sale_unit_price
from shop.core.products import get_product, set_fixed_price, set_sale_until, upsert_product
from shop.tools.export_public import build_payload

from test_online_orders import _fake_urlopen, _sample_order


def _seed_dish(conn, code="BGOI03", cost=200, price=350):
    upsert_product(conn, code, "Bánh gối – set 3 chiếc", "set", cost, source="test")
    set_sale_until(conn, code, "2099-12-31")
    set_fixed_price(conn, code, price)


def test_sale_unit_price_prefers_fixed_price():
    assert sale_unit_price(200, 7, 350) == 350
    assert sale_unit_price(200, 7, None) == 214  # 200 * 1.07


def test_set_fixed_price_rejects_zero_and_clears_with_none(conn):
    _seed_dish(conn)
    with pytest.raises(ValueError):
        set_fixed_price(conn, "BGOI03", 0)
    set_fixed_price(conn, "BGOI03", None)
    assert get_product(conn, "BGOI03")["fixed_price"] is None


def test_every_customer_pays_the_fixed_price_and_dish_cost_is_not_recorded(conn):
    _seed_dish(conn, cost=200, price=350)
    cust = add_customer(conn, "Chi A", default_markup_pct=12)
    inv = create_invoice(conn, cust)
    add_line(conn, inv, "BGOI03", qty=2, markup_pct=12)

    line = get_invoice(conn, inv)["lines"][0]
    assert line["unit_price"] == 350  # not 200 * 1.12
    assert (line["cost_price_snapshot"], line["is_dish"]) == (0, 1)
    assert invoice_profit(conn, inv) == 0  # not typed yet: never the whole revenue


def test_typed_dish_profit_adds_to_grocery_profit_and_leaves_debt_alone(conn):
    _seed_dish(conn, price=350)
    upsert_product(conn, "BUN01", "Bun", "goi", 100, source="test")
    cust = add_customer(conn, "Chi B")
    inv = create_invoice(conn, cust)
    add_line(conn, inv, "BGOI03", qty=2)
    add_line(conn, inv, "BUN01", qty=1)  # 107, profit 7
    add_custom_line(conn, inv, "Phi giao", 50)  # fee: all profit
    finalize_invoice(conn, inv)
    debt = customer_debt(conn, cust)
    assert (debt, total_profit(conn)) == (857, 57)
    assert invoices_missing_dish_profit(conn) == [{"id": inv, "customer": "Chi B"}]

    set_dish_profit(conn, inv, 120)  # finalized invoices accept it too

    assert (customer_debt(conn, cust), total_profit(conn)) == (debt, 177)
    assert get_invoice(conn, inv)["total"] == 857
    assert invoices_missing_dish_profit(conn) == []


def test_dish_profit_is_ignored_once_no_dish_line_is_left(conn):
    _seed_dish(conn)
    inv = create_invoice(conn, add_customer(conn, "Chi C"))
    line_id = add_line(conn, inv, "BGOI03", qty=1)
    set_dish_profit(conn, inv, 90)
    update_line(conn, line_id, qty=2)
    assert invoice_profit(conn, inv) == 90
    conn.execute("DELETE FROM invoice_lines WHERE id = ?", (line_id,))
    assert invoice_profit(conn, inv) == 0


def test_migration_marks_old_dish_lines_and_their_discounts(tmp_path):
    from importlib import resources

    conn = sqlite3.connect(tmp_path / "old.sqlite")
    for f in sorted((resources.files("shop.db") / "migrations").iterdir(), key=lambda f: f.name):
        if f.name.endswith(".sql") and int(f.name[:3]) < 24:
            conn.executescript(f.read_text(encoding="utf-8") + f"\nPRAGMA user_version = {int(f.name[:3])};")
    conn.execute("INSERT INTO products (code, name, updated_at, sale_until) VALUES ('MON', 'm', 'x', '2026-11-20')")
    conn.execute("INSERT INTO products (code, name, updated_at) VALUES ('KHO', 'k', 'x')")
    conn.execute("INSERT INTO customers (name, created_at) VALUES ('a', 'x')")
    conn.execute("INSERT INTO invoices (customer_id, invoice_date, status, created_at) VALUES (1, '2026-11-20', 'finalized', 'x')")
    for code, note in [("MON", None), ("", "bulk:1"), ("KHO", None)]:
        conn.execute(
            "INSERT INTO invoice_lines (invoice_id, product_code, product_name_snapshot, qty, cost_price_snapshot, "
            "unit_price, line_total, note) VALUES (1, ?, 'x', 1, 60, 100, 100, ?)",
            (code, note),
        )
    conn.commit()
    migrate(conn)
    assert [r[0] for r in conn.execute("SELECT is_dish FROM invoice_lines ORDER BY id")] == [1, 1, 0]
    assert invoice_profit(conn, 1) == 40  # only the grocery line until dish profit is typed
    conn.close()


def test_invoice_editor_types_the_dish_profit_after_finalizing(conn, qapp, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    from shop.ui.invoice_editor import COL_COST, COL_QTY, InvoiceEditorDialog

    _seed_dish(conn)
    inv = create_invoice(conn, add_customer(conn, "Chi D"))
    add_line(conn, inv, "BGOI03", qty=1)
    editor = InvoiceEditorDialog(None, conn, inv)
    assert editor.table.item(0, COL_COST).text() == "—"
    editor.table.item(0, COL_QTY).setText("3")  # editing a dish line still works
    assert get_invoice(conn, inv)["total"] == 1050
    finalize_invoice(conn, inv)
    editor.refresh()
    assert "chưa nhập" in editor.dish_profit_label.text()
    assert not editor.dish_profit_btn.isHidden()
    monkeypatch.setattr(QInputDialog, "getInt", staticmethod(lambda *a, **k: (150, True)))
    editor.edit_dish_profit()
    assert invoice_profit(conn, inv) == 150
    assert "150" in editor.dish_profit_label.text()


def test_internal_customer_pays_the_dish_sale_price(conn):
    _seed_dish(conn, cost=200, price=350)
    owner = add_customer(conn, "Dùng nội bộ", default_markup_pct=0, internal=1)
    inv = create_invoice(conn, owner)
    add_line(conn, inv, "BGOI03", qty=1, markup_pct=0)
    assert get_invoice(conn, inv)["lines"][0]["unit_price"] == 350
    finalize_invoice(conn, inv)
    assert invoices_missing_dish_profit(conn) == []  # never counted toward profit


def test_web_and_channel_show_the_fixed_price_without_leaking_the_field(conn):
    _seed_dish(conn, cost=200, price=350)
    item = next(i for i in build_payload(conn)["items"] if i["code"] == "BGOI03")
    assert item["price"] == 350
    assert "fixed_price" not in item
    assert "350 RUB" in build_caption(get_product(conn, "BGOI03"))


def test_edit_dialog_opens_for_an_existing_dish_and_keeps_its_price(qapp, conn):
    # Regression: the "Món ăn đặt trước" toggle slot ran before the price
    # spin existed, raising AttributeError when editing a dish.
    from shop.ui.dialogs import ProductDialog

    _seed_dish(conn, cost=84, price=350)
    dlg = ProductDialog(product=get_product(conn, "BGOI03"))
    assert not dlg.fixed_price_spin.isHidden()
    assert dlg.fixed_price_value() == 350
    dlg.grocery_radio.setChecked(True)
    assert dlg.fixed_price_spin.isHidden()
    assert dlg.fixed_price_value() is None


def test_online_order_for_a_dish_skips_batches_and_is_invoiced_at_the_fixed_price(conn, monkeypatch):
    _seed_dish(conn, cost=200, price=350)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        _fake_urlopen({"orders": [_sample_order("sync:0001-111-ab", code="BGOI03", qty=2, name="Bánh gối", price=350)]}),
    )
    sync_from_bot(conn, "https://example.test", "secret")
    batch_id = close_batch(conn)
    assert list_online_orders(conn)[0]["batch_id"] is None
    # Cooked by the owner, never on a supplier invoice: not "short".
    assert batch_shortage_report(conn, batch_id) == []

    order_id = list_online_orders(conn)[0]["id"]
    invoice_id, dropped, excluded = convert_to_invoice(conn, order_id, add_customer(conn, "Khach", default_markup_pct=10))
    assert (dropped, excluded) == ([], [])
    line = get_invoice(conn, invoice_id)["lines"][0]
    assert (line["qty"], line["unit_price"], line["line_total"]) == (2, 350, 700)
