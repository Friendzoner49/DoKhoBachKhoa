"""The per-customer statement under the Customers table (29/11/2026): its last
running balance must equal the debt column."""

from shop.core.customers import add_customer
from PySide6.QtCore import Qt

from shop.core.invoices import (
    DISH_GROUP,
    add_custom_line,
    cancel_invoice,
    create_invoice,
    finalize_invoice,
    invoice_groups,
)
from shop.core.online_orders import _insert_online_order, link_customer
from shop.core.payments import add_payment
from shop.core.summary import PAID, UNPAID, customer_debt, customer_ledger
from shop.ui.customers_page import DEBT_COL, NO_CUSTOMER_TEXT, CustomersPage
from shop.ui.invoices_page import ID_ROLE, InvoicesPage


def _invoice(conn, customer_id, day, *amounts, status="finalized"):
    invoice_id = create_invoice(conn, customer_id)
    conn.execute("UPDATE invoices SET invoice_date = ? WHERE id = ?", (day, invoice_id))
    for amount in amounts:
        add_custom_line(conn, invoice_id, "Hàng thử", amount)
    if status == "finalized":
        finalize_invoice(conn, invoice_id)
    elif status == "cancelled":
        cancel_invoice(conn, invoice_id)
    return invoice_id


def _seed(conn):
    cid = add_customer(conn, "Khach B", opening_balance=100)
    first = _invoice(conn, cid, "2026-11-01", 500, -50)  # with a discount line
    add_payment(conn, cid, 300, paid_at="2026-11-01")
    second = _invoice(conn, cid, "2026-11-05", 700)
    draft = _invoice(conn, cid, "2026-11-06", 999, status="draft")
    cancelled = _invoice(conn, cid, "2026-11-07", 888, status="cancelled")
    add_payment(conn, cid, 200, paid_at="2026-11-08")
    link_customer(conn, "111", cid)
    _insert_online_order(conn, {
        "key": "sync:0000000005000-111-ab", "telegram_chat_id": 111, "total_estimated": 161,
        "lines": [{"code": "BUN01", "qty": 1, "name": "Bún", "price": 161}],
    })
    return cid, first, second, draft, cancelled


def test_ledger_explains_the_debt(conn):
    cid, first, second, draft, cancelled = _seed(conn)
    ledger = customer_ledger(conn, cid)
    counted = [r for r in ledger["rows"] if r["balance"] is not None]
    assert [r["kind"] for r in counted] == ["opening", "invoice", "payment", "invoice", "payment"]
    assert [r["balance"] for r in counted] == [100, 550, 250, 950, 750]
    assert ledger["debt"] == customer_debt(conn, cid) == 750
    assert ledger["debt"] == ledger["opening"] + ledger["invoiced"] - ledger["paid"]
    # 500 paid: 100 opening, then 400 of the first invoice's 450
    assert [r["status"] for r in counted if r["kind"] == "invoice"] == ["◐ Còn thiếu 50 ₽", UNPAID]
    assert counted[0]["status"] == PAID  # the opening balance is settled first
    rest = [(r["kind"], r["id"]) for r in ledger["rows"] if r["balance"] is None]
    assert rest[:2] == [("draft", draft), ("cancelled", cancelled)]
    assert rest[2][0] == "online"


def test_internal_customer_has_no_balance(conn):
    cid = add_customer(conn, "Toi", internal=1)
    _invoice(conn, cid, "2026-11-01", 500)
    ledger = customer_ledger(conn, cid)
    assert ledger["debt"] == 0
    assert [(r["kind"], r["balance"], r["status"]) for r in ledger["rows"]] == [("invoice", None, "")]


def test_clicking_a_customer_shows_the_ledger_and_refresh_keeps_it(conn, qapp):
    add_customer(conn, "Khach A")
    cid = _seed(conn)[0]
    page = CustomersPage(conn)
    assert page.ledger_label.text() == NO_CUSTOMER_TEXT
    page.table.selectRow(1)
    assert "750 ₽" in page.customer_total_label.text()
    assert "750 ₽" in page.total_label.text() and "1 khách còn nợ" in page.total_label.text()
    assert page.ledger_table.rowCount() == 6  # payments are not listed

    add_payment(conn, cid, 750, paid_at="2026-11-09")
    page.refresh()
    assert page._selected_id() == cid
    assert ">0 ₽<" in page.customer_total_label.text()
    assert "0 khách còn nợ" in page.total_label.text()


def test_clicking_a_column_title_sorts_by_number_and_keeps_the_customer(conn, qapp):
    for name, owed in (("An", 950), ("Bình", 1200), ("Chi", 0)):
        add_customer(conn, name, opening_balance=owed)
    page = CustomersPage(conn)
    names = lambda: [page.table.item(r, 0).text() for r in range(3)]
    assert names() == ["An", "Bình", "Chi"]
    page.table.selectRow(0)
    page.table.sortItems(DEBT_COL, Qt.SortOrder.DescendingOrder)
    assert names() == ["Bình", "An", "Chi"]
    assert page.ledger_label.text().startswith("An:")
    page.refresh()
    assert names() == ["Bình", "An", "Chi"]
    assert page.ledger_label.text().startswith("An:")


def _batch(conn, invoice_id, batch_id):
    conn.execute(
        "INSERT INTO online_orders (source_key, telegram_chat_id, customer_label, status, linked_invoice_id, "
        "placed_at, synced_at, batch_id) VALUES (?, '1', 'x', 'da_tao_hoa_don', ?, '2026-11-01', '2026-11-01', ?)",
        (f"k{invoice_id}", invoice_id, batch_id),
    )


def test_invoices_grouped_by_batch_with_dishes_first(conn, qapp):
    cid = add_customer(conn, "Khach C")
    for batch_id in (1, 2):
        conn.execute("INSERT INTO order_batches (id, closed_at) VALUES (?, ?)", (batch_id, f"2026-11-0{batch_id}T09:00:00"))
    old = _invoice(conn, cid, "2026-11-01", 100)
    new = _invoice(conn, cid, "2026-11-02", 200)
    dish = _invoice(conn, cid, "2026-11-02", 300)
    loose = _invoice(conn, cid, "2026-11-03", 400, status="draft")
    conn.execute("UPDATE invoice_lines SET is_dish = 1 WHERE invoice_id = ?", (dish,))
    for invoice_id, batch_id in ((old, 1), (new, 2), (dish, 2)):
        _batch(conn, invoice_id, batch_id)
    add_payment(conn, cid, 100, paid_at="2026-11-01")

    groups = invoice_groups(conn)
    assert [(key, [i["id"] for i in invoices]) for key, _, invoices in groups] == [
        (DISH_GROUP, [dish]), (2, [new]), (1, [old]), (None, [loose])]

    page = InvoicesPage(conn)
    tops = lambda: [page.tree.topLevelItem(i) for i in range(page.tree.topLevelItemCount())]
    assert [g.text(0).split(" — ")[0] for g in tops()] == [
        "Món đặt trước", "Đợt #2 (chốt 02/11/2026)", "Đợt #1 (chốt 01/11/2026)", "Chưa thuộc đợt nào"]
    assert not any(g.isExpanded() for g in tops())
    assert tops()[1].text(5) == "Còn thu 200 ₽" and tops()[2].text(5) == ""
    assert tops()[3].text(3) == "1 nháp"

    page.tree.setCurrentItem(tops()[1])  # a group header is not an invoice
    assert page._selected_id() is None
    tops()[1].setExpanded(True)
    page.tree.setCurrentItem(tops()[1].child(0))
    page.refresh()
    assert [g.isExpanded() for g in tops()] == [False, True, False, False]
    assert page.tree.currentItem().data(0, ID_ROLE) == new
