""""Cập nhật website ngay?" after applying supplier prices, "Mở bán lại món" and
the "Việc cần làm" tab (29/11/2026)."""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QPushButton

from shop.core.customers import add_customer
from shop.core.invoices import add_line as add_invoice_line
from shop.core.invoices import create_invoice as create_customer_invoice
from shop.core.invoices import finalize_invoice
from shop.core.products import get_product, set_active, set_in_stock, set_option, set_sale_until, upsert_product
from shop.core.reopen import dishes_to_reopen, reopen_dishes
from shop.core.stock import remaining, set_stock_limit
from shop.core.supplier_invoices import add_line, create_invoice, set_paid
from shop.core.todo import todo_items
from shop.ui import publish_helper
from shop.ui.dialogs import ProductDialog
from shop.ui.main_window import MainWindow
from shop.ui.products_page import ProductsPage
from shop.ui.reopen_dialog import ReopenDishesDialog
from shop.ui.supplier_invoice_dialog import SupplierInvoiceDialog

import pytest

NOW = datetime(2026, 11, 29, 12, 0).astimezone()


def _answer(monkeypatch, button):
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: button))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))


@pytest.mark.parametrize("button, calls", [(QMessageBox.StandardButton.Yes, 1), (QMessageBox.StandardButton.No, 0)])
def test_apply_asks_before_publishing(conn, qapp, monkeypatch, button, calls):
    upsert_product(conn, "BUN01", "Bún khô", "goi", 150, source="test")
    invoice_id = create_invoice(conn)
    add_line(conn, invoice_id, "Bun", 1, "goi", 160, matched_code="BUN01")
    published = []
    monkeypatch.setattr(publish_helper.site, "publish", lambda: published.append(1) or "Đã cập nhật")
    _answer(monkeypatch, button)
    SupplierInvoiceDialog(None, conn, invoice_id=invoice_id).apply_changes()
    assert get_product(conn, "BUN01")["cost_price"] == 160
    assert len(published) == calls


def _two_closed_sizes(conn):
    for code, label in [("BG3", "Set 3"), ("BG5", "Set 5")]:
        upsert_product(conn, code, f"Bánh gối {label}", "set", 84, source="test")
        set_option(conn, code, "Bánh gối", label)
        set_sale_until(conn, code, "2026-11-20")
        set_stock_limit(conn, code, 8, now=datetime(2026, 11, 18, 9, 0).astimezone())
        set_active(conn, code, False)
    conn.execute(
        "INSERT INTO online_orders (source_key, telegram_chat_id, customer_label, total_estimated, placed_at, synced_at) "
        "VALUES ('k', '1', 'A', 0, '2026-11-19T10:00:00+00:00', '2026-11-19T10:00:00+00:00')"
    )
    conn.execute("INSERT INTO online_order_lines (online_order_id, code, qty, name_at_order, price_at_order) VALUES (1, 'BG3', 5, 'x', 0)")


def test_reopen_brings_back_every_size_with_a_fresh_count(conn):
    _two_closed_sizes(conn)
    assert [d["code"] for d in dishes_to_reopen(conn, NOW)] == ["BG3", "BG5"]
    reopen_dishes(conn, {"BG3": 8, "BG5": 6}, "2026-12-05", "20:00", now=NOW)
    for code, limit in [("BG3", 8), ("BG5", 6)]:
        p = get_product(conn, code)
        assert (p["active"], p["in_stock"], p["sale_until"], p["sale_until_time"]) == (1, 1, "2026-12-05", "20:00")
        assert remaining(conn, p) == limit
    assert dishes_to_reopen(conn, NOW) == []


def test_reopen_refuses_a_past_deadline_and_writes_nothing(conn):
    _two_closed_sizes(conn)
    with pytest.raises(ValueError):
        reopen_dishes(conn, {"BG3": 8}, "2026-11-29", "11:00", now=NOW)
    assert not get_product(conn, "BG3")["active"]


def test_closed_dish_detail_offers_reopen_for_all_its_sizes(conn, qapp, monkeypatch):
    _two_closed_sizes(conn)
    upsert_product(conn, "BUN01", "Bún khô", "goi", 150, source="test")
    seen = {}

    def _press_reopen(self):
        seen["button"] = any(b.text() == "🔁 Mở bán lại món…" for b in self.findChildren(QPushButton))
        if seen["button"]:
            self._request_reopen()
        return 0

    def _fake_reopen(self):
        seen["codes"] = list(self.limits())
        return 0

    monkeypatch.setattr(ProductDialog, "exec", _press_reopen)
    monkeypatch.setattr(ReopenDishesDialog, "exec", _fake_reopen)
    page = ProductsPage(conn)
    page.show_hidden_check.setChecked(True)
    for code, closed in [("BG3", True), ("BUN01", False)]:
        seen.clear()
        page.table.selectRow(next(r for r in range(page.table.rowCount()) if page.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == code))
        page.edit_product()
        assert seen["button"] is closed
        assert seen.get("codes") == (["BG3", "BG5"] if closed else None)
    assert get_product(conn, "BG3")["sale_until"] == "2026-11-20"


def test_toolbar_reopen_button_targets_the_selected_dish_or_all_closed_ones(conn, qapp, monkeypatch):
    _two_closed_sizes(conn)
    upsert_product(conn, "BUN01", "Bún khô", "goi", 150, source="test")
    seen = {}

    def _fake_reopen(self):
        seen["codes"] = list(self.limits())
        return 0

    monkeypatch.setattr(ReopenDishesDialog, "exec", _fake_reopen)
    page = ProductsPage(conn, kind="dish")
    assert ProductsPage(conn, kind="grocery").reopen_btn.isHidden()
    page.show_hidden_check.setChecked(True)
    page.table.clearSelection()
    page.reopen_btn.click()
    assert seen["codes"] == ["BG3", "BG5"]  # nothing selected: every closed dish
    seen.clear()
    page.table.selectRow(next(r for r in range(page.table.rowCount()) if page.table.item(r, 0).text() == "BG3"))
    page.reopen_btn.click()
    assert seen["codes"] == ["BG3", "BG5"]  # the dish row selected: all its sizes


def test_paused_dish_before_its_deadline_is_not_a_reopen(conn):
    upsert_product(conn, "XOI", "Xôi", "suat", 50, source="test")
    set_sale_until(conn, "XOI", "2026-12-10")
    set_in_stock(conn, "XOI", False)
    assert dishes_to_reopen(conn, NOW) == []
    set_active(conn, "XOI", False)
    assert dishes_to_reopen(conn, NOW) == []


def test_todo_lists_waiting_work_and_opens_the_right_tab(conn, qapp):
    assert todo_items(conn) == []
    upsert_product(conn, "FREE", "Đậu phụ", "hop", 0, source="test")
    upsert_product(conn, "BUN01", "Bún khô", "goi", 150, source="test")
    invoice_id = create_invoice(conn)
    add_line(conn, invoice_id, "Bun", 2, "goi", 160)
    conn.execute(
        "INSERT INTO online_orders (source_key, telegram_chat_id, customer_label, total_estimated, placed_at, synced_at) "
        "VALUES ('k', '1', 'A', 0, '2026-11-19T10:00:00+00:00', '2026-11-19T10:00:00+00:00')"
    )
    conn.execute("INSERT INTO online_order_lines (online_order_id, code, qty, name_at_order, price_at_order) VALUES (1, 'BUN01', 1, 'x', 0)")

    items = todo_items(conn)
    assert [i["target"] for i in items] == ["online", "supplier", "products"]
    assert "320 ₽" in items[1]["detail"]

    window = MainWindow(conn)
    assert window._tabs.tabText(window._tabs.indexOf(window.todo_page)) == "Việc cần làm (3)"
    window.todo_page.table.selectRow(2)
    window.todo_page.open_selected()
    assert window._tabs.currentWidget() is window.products_page

    set_paid(conn, invoice_id, True)
    assert [i["target"] for i in todo_items(conn)] == ["online", "products"]


def test_todo_row_for_missing_dish_profit_opens_the_dish_invoices_tab(conn, qapp):
    upsert_product(conn, "XOI", "Xôi", "suat", 0, source="test")
    set_sale_until(conn, "XOI", "2026-12-10")
    inv = create_customer_invoice(conn, add_customer(conn, "Chi A"))
    add_invoice_line(conn, inv, "XOI", 1, unit_price_override=300)
    finalize_invoice(conn, inv)
    # a dish is not "missing a cost price", only its invoice's profit
    assert [(i["target"], i["detail"]) for i in todo_items(conn)] == [("dish_invoices", f"#{inv} Chi A")]

    window = MainWindow(conn)
    window.todo_page.table.selectRow(0)
    window.todo_page.open_selected()
    assert window._tabs.currentWidget() is window.dishes_page
    assert window.dishes_page.tabs.currentWidget() is window.dishes_page.invoices_page


def test_dishes_and_dry_goods_are_kept_apart_in_the_app(conn, qapp):
    from shop.core.invoices import DISH_GROUP

    upsert_product(conn, "XOI", "Xôi", "suat", 0, source="test")
    set_sale_until(conn, "XOI", "2026-12-10")
    upsert_product(conn, "BUN01", "Bún khô", "gói", 150, source="test")
    cid = add_customer(conn, "Chi A")
    dish_inv = create_customer_invoice(conn, cid)
    add_invoice_line(conn, dish_inv, "XOI", 1, unit_price_override=300)
    dry_inv = create_customer_invoice(conn, cid)
    add_invoice_line(conn, dry_inv, "BUN01", 1)
    window = MainWindow(conn)

    def codes(page):
        return {page.table.item(r, 0).text() for r in range(page.table.rowCount())}

    assert codes(window.dishes_page.products_page) == {"XOI"}
    assert codes(window.products_page) == {"BUN01"}

    def invoice_ids(page):
        ids = set()
        for i in range(page.tree.topLevelItemCount()):
            group = page.tree.topLevelItem(i)
            ids |= {group.child(j).text(0) for j in range(group.childCount())}
        return ids

    assert invoice_ids(window.dishes_page.invoices_page) == {f"#{dish_inv}"}
    assert invoice_ids(window.invoices_page) == {f"#{dry_inv}"}
    assert window.dishes_page.orders_page.kind == "dish" and window.online_orders_page.kind == "grocery"
