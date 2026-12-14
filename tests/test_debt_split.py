"""Debt split into pre-order dishes and dry goods (12/12/2026): the two parts always add up
to the customer's one debt."""
from shop.core.customers import add_customer
from shop.core.invoices import add_custom_line, create_invoice, finalize_invoice
from shop.core.payments import add_payment
from shop.core.summary import customer_debt, customer_debt_split
from shop.ui.customers_page import HEADERS, CustomersPage


def _invoice(conn, cid, day, dish, grocery):
    inv = create_invoice(conn, cid)
    conn.execute("UPDATE invoices SET invoice_date = ? WHERE id = ?", (day, inv))
    if dish:
        add_custom_line(conn, inv, "Món", dish)
        conn.execute("UPDATE invoice_lines SET is_dish = 1 WHERE invoice_id = ?", (inv,))
    if grocery:
        add_custom_line(conn, inv, "Đồ khô", grocery)
    finalize_invoice(conn, inv)
    return inv


def test_split_adds_up_to_the_single_debt_through_payments(conn):
    cid = add_customer(conn, "Khach", opening_balance=50)
    dish_only = _invoice(conn, cid, "2026-11-01", 300, 0)
    _invoice(conn, cid, "2026-11-02", 0, 200)
    assert customer_debt_split(conn, cid) == {"dish": 300, "grocery": 250, "total": 550}
    add_payment(conn, cid, 300, invoice_ids=[dish_only])  # the dish invoice is paid
    assert customer_debt_split(conn, cid) == {"dish": 0, "grocery": 250, "total": 250}
    add_payment(conn, cid, 400)  # overpaid: the credit shows on the dry-goods side
    split = customer_debt_split(conn, cid)
    assert split["dish"] + split["grocery"] == customer_debt(conn, cid) == -150


def test_mixed_invoice_shares_its_unpaid_rest_by_line_totals(conn):
    cid = add_customer(conn, "Khach")
    inv = _invoice(conn, cid, "2026-11-01", 300, 100)
    add_payment(conn, cid, 200, invoice_ids=[inv])
    split = customer_debt_split(conn, cid)
    assert split == {"dish": 150, "grocery": 50, "total": 200}


def test_customers_table_shows_the_two_debts_beside_the_total(conn, qapp):
    cid = add_customer(conn, "Khach")
    _invoice(conn, cid, "2026-11-01", 300, 100)
    page = CustomersPage(conn)
    row = [page.table.item(0, c).text() for c in range(len(HEADERS))]
    assert HEADERS[1:4] == ["Công nợ hiện tại (RUB)", "Nợ đồ khô", "Nợ món đặt"]
    assert row[1:4] == ["400", "100", "300"]
