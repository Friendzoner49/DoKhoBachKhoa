# FILE: tests/test_delivery.py
"""Theo dõi đã giao hàng: migration 032, core.invoices.set_delivered và cột
"Giao hàng" + hai nút + ô "Chỉ hiện đơn chưa giao" của InvoicesPage."""
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from shop.core.customers import add_customer
from shop.core.invoices import add_line, cancel_invoice, create_invoice, finalize_invoice, set_delivered
from shop.core.products import upsert_product
from shop.db import migrate
from shop.ui.invoices_page import DELIVERY_COL, ID_ROLE, InvoicesPage


def _seed_product(conn):
    upsert_product(conn, "BADAM1", "Banh Da Me 350gr", "goi", 350, source="test")


def _invoice(conn, customer_id, finalize=True):
    inv = create_invoice(conn, customer_id)
    add_line(conn, inv, "BADAM1", qty=1)
    if finalize:
        finalize_invoice(conn, inv)
    return inv


def _delivered_at(conn, invoice_id):
    return conn.execute("SELECT delivered_at FROM invoices WHERE id = ?", (invoice_id,)).fetchone()[0]


def _make_internal(conn, customer_id):
    # cột customers.internal là cột list_customers() trả về dưới tên "internal"
    conn.execute("UPDATE customers SET internal = 1 WHERE id = ?", (customer_id,))
    conn.commit()


# ---------- migration ----------

def test_migration_file_exists():
    assert (Path(migrate.__file__).parent / "migrations" / "032_invoice_delivered.sql").is_file()


def test_new_database_has_delivered_at_column(conn):
    cols = {row[1] for row in conn.execute("PRAGMA table_info(invoices)")}
    assert "delivered_at" in cols


def test_new_invoice_starts_not_delivered(conn):
    _seed_product(conn)
    inv = _invoice(conn, add_customer(conn, "Chi A"))
    assert _delivered_at(conn, inv) is None


# ---------- core.invoices.set_delivered ----------

def test_set_delivered_marks_a_finalized_invoice_once(conn):
    _seed_product(conn)
    inv = _invoice(conn, add_customer(conn, "Chi A"))

    assert set_delivered(conn, [inv]) == 1
    stamp = _delivered_at(conn, inv)
    assert stamp

    assert set_delivered(conn, [inv]) == 0  # đã giao rồi: không tính là đổi
    assert _delivered_at(conn, inv) == stamp  # và không ghi đè giờ cũ


def test_set_delivered_skips_drafts(conn):
    _seed_product(conn)
    draft = _invoice(conn, add_customer(conn, "Chi A"), finalize=False)
    assert set_delivered(conn, [draft]) == 0
    assert _delivered_at(conn, draft) is None


def test_set_delivered_skips_cancelled_invoices(conn):
    _seed_product(conn)
    inv = _invoice(conn, add_customer(conn, "Chi A"))
    cancel_invoice(conn, inv)
    assert set_delivered(conn, [inv]) == 0
    assert _delivered_at(conn, inv) is None


def test_set_delivered_false_takes_the_mark_back(conn):
    _seed_product(conn)
    inv = _invoice(conn, add_customer(conn, "Chi A"))
    set_delivered(conn, [inv])

    assert set_delivered(conn, [inv], delivered=False) == 1
    assert _delivered_at(conn, inv) is None
    assert set_delivered(conn, [inv], delivered=False) == 0  # chưa giao sẵn rồi


def test_set_delivered_many_ids_counts_only_real_changes(conn):
    _seed_product(conn)
    cust = add_customer(conn, "Chi A")
    a, b = _invoice(conn, cust), _invoice(conn, cust)
    draft = _invoice(conn, cust, finalize=False)

    assert set_delivered(conn, [a, b, draft]) == 2
    assert _delivered_at(conn, a) and _delivered_at(conn, b)
    assert _delivered_at(conn, draft) is None
    assert set_delivered(conn, []) == 0


# ---------- ui.invoices_page.InvoicesPage ----------

@pytest.fixture
def shop_data(conn):
    """2 hóa đơn hoàn tất của khách thường, 1 của khách nội bộ, 1 nháp — cùng
    một nhóm "Chưa thuộc đợt nào" (không có đơn online nào)."""
    _seed_product(conn)
    a = add_customer(conn, "Chi A")
    b = add_customer(conn, "Anh B")
    home = add_customer(conn, "Nha minh")
    _make_internal(conn, home)
    return {
        "a": _invoice(conn, a),
        "b": _invoice(conn, b),
        "home": _invoice(conn, home),
        "draft": _invoice(conn, a, finalize=False),
    }


def _rows(page):
    """invoice id -> dòng con (tạo lại mỗi lần _fill_tree nên phải lấy lại)."""
    rows = {}
    for i in range(page.tree.topLevelItemCount()):
        group = page.tree.topLevelItem(i)
        for j in range(group.childCount()):
            child = group.child(j)
            rows[child.data(0, ID_ROLE)] = child
    return rows


def _group(page):
    assert page.tree.topLevelItemCount() == 1
    return page.tree.topLevelItem(0)


def _select(page, *items):
    page.tree.clearSelection()
    for item in items:
        item.setSelected(True)


def _delivery_texts(page, data):
    rows = _rows(page)
    return {name: rows[inv].text(DELIVERY_COL) for name, inv in data.items() if inv in rows}


def test_delivery_column_shows_pending_and_blank(qapp, conn, shop_data):
    page = InvoicesPage(conn)

    assert _delivery_texts(page, shop_data) == {
        "a": "⏳ Chưa giao",
        "b": "⏳ Chưa giao",
        "home": "",  # khách nội bộ không cần giao
        "draft": "",  # nháp chưa phải đơn thật
    }
    assert _group(page).text(DELIVERY_COL) == "Đã giao 0/2"


def test_mark_one_invoice_delivered(qapp, conn, shop_data):
    page = InvoicesPage(conn)
    _select(page, _rows(page)[shop_data["a"]])

    page.mark_delivered(True)

    texts = _delivery_texts(page, shop_data)
    assert texts["a"] == "✅ Đã giao"
    assert texts["b"] == "⏳ Chưa giao"
    assert _group(page).text(DELIVERY_COL) == "Đã giao 1/2"
    assert _delivered_at(conn, shop_data["a"])
    assert _delivered_at(conn, shop_data["b"]) is None


def test_ctrl_selection_marks_several(qapp, conn, shop_data):
    page = InvoicesPage(conn)
    rows = _rows(page)
    _select(page, rows[shop_data["a"]], rows[shop_data["b"]])

    page.mark_delivered(True)

    assert _group(page).text(DELIVERY_COL) == "✅ Giao đủ 2/2"


def test_selecting_the_batch_marks_the_whole_batch_but_not_internal_or_draft(qapp, conn, shop_data):
    page = InvoicesPage(conn)
    _select(page, _group(page))

    page.mark_delivered(True)

    texts = _delivery_texts(page, shop_data)
    assert texts["a"] == texts["b"] == "✅ Đã giao"
    assert _group(page).text(DELIVERY_COL) == "✅ Giao đủ 2/2"
    assert _delivered_at(conn, shop_data["home"]) is None  # khách nội bộ bị bỏ qua
    assert _delivered_at(conn, shop_data["draft"]) is None


def test_undo_button_takes_the_mark_back(qapp, conn, shop_data):
    page = InvoicesPage(conn)
    _select(page, _group(page))
    page.mark_delivered(True)

    _select(page, _rows(page)[shop_data["a"]])
    page.mark_delivered(False)

    texts = _delivery_texts(page, shop_data)
    assert texts["a"] == "⏳ Chưa giao"
    assert texts["b"] == "✅ Đã giao"
    assert _group(page).text(DELIVERY_COL) == "Đã giao 1/2"
    assert _delivered_at(conn, shop_data["a"]) is None


def test_pending_only_hides_delivered_and_empty_batches(qapp, conn, shop_data):
    page = InvoicesPage(conn)
    _select(page, _rows(page)[shop_data["a"]])
    page.mark_delivered(True)

    page.pending_only.setChecked(True)
    # chỉ còn đơn chưa giao; nháp và khách nội bộ cũng ẩn
    assert set(_rows(page)) == {shop_data["b"]}

    _select(page, _rows(page)[shop_data["b"]])
    page.mark_delivered(True)
    assert page.tree.topLevelItemCount() == 0  # đợt giao đủ thì ẩn luôn

    page.pending_only.setChecked(False)
    assert set(_rows(page)) == set(shop_data.values())


def test_mark_without_selection_only_explains(qapp, conn, shop_data, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: shown.append(a)))
    page = InvoicesPage(conn)
    page.tree.clearSelection()

    page.mark_delivered(True)

    assert len(shown) == 1
    assert all(_delivered_at(conn, inv) is None for inv in shop_data.values())
