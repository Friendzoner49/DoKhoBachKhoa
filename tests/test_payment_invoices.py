"""Money paid for a ticked invoice stays on that invoice (30/11/2026): older
invoices keep their full amount owed."""
from importlib import resources

from PySide6.QtCore import Qt

from shop.core.customers import add_customer
from shop.core.invoices import add_custom_line, cancel_invoice, create_invoice, delete_invoice, finalize_invoice
from shop.core.payments import add_payment, delete_payment
from shop.core.reset import reset_transactional_data
from shop.core.summary import customer_debt, customer_ledger, unpaid_invoices
from shop.ui.dialogs import PaymentDialog


def _invoice(conn, customer_id, amount):
    invoice_id = create_invoice(conn, customer_id)
    add_custom_line(conn, invoice_id, "Hàng thử", amount)
    finalize_invoice(conn, invoice_id)
    return invoice_id


def _three(conn, opening=0):
    cid = add_customer(conn, "Khach D", opening_balance=opening)
    return cid, [_invoice(conn, cid, amount) for amount in (3331, 2341, 4892)]


def _owed(conn, cid):
    return {u["id"]: u["remaining"] for u in unpaid_invoices(conn, cid)}


def test_paying_a_later_invoice_leaves_the_older_ones(conn):
    cid, (a, b, c) = _three(conn)
    payment = add_payment(conn, cid, 4892, invoice_ids=[c])
    assert _owed(conn, cid) == {a: 3331, b: 2341}
    assert customer_debt(conn, cid) == 5672
    delete_payment(conn, payment)
    assert _owed(conn, cid) == {a: 3331, b: 2341, c: 4892}
    assert conn.execute("SELECT COUNT(*) FROM payment_invoices").fetchone()[0] == 0


def test_short_excess_and_untied_money(conn):
    cid, (a, b, c) = _three(conn, opening=100)
    add_payment(conn, cid, 892, invoice_ids=[c])  # short: the rest of #c stays owed
    assert _owed(conn, cid) == {a: 3331, b: 2341, c: 4000}
    assert customer_ledger(conn, cid)["rows"][0]["status"].endswith("Chưa thanh toán")  # opening untouched
    add_payment(conn, cid, 2500, invoice_ids=[b])  # 159 more than #b: 100 to the opening balance, 59 to #a
    assert _owed(conn, cid) == {a: 3272, c: 4000}
    add_payment(conn, cid, 3272)  # nothing ticked: oldest first
    assert _owed(conn, cid) == {c: 4000}
    assert customer_debt(conn, cid) == 4000


def test_money_for_a_cancelled_invoice_goes_back_to_the_oldest(conn):
    cid, (a, b, c) = _three(conn)
    add_payment(conn, cid, 4892, invoice_ids=[c])
    cancel_invoice(conn, c)
    assert _owed(conn, cid) == {b: 780}
    delete_invoice(conn, c)
    assert _owed(conn, cid) == {b: 780}


def test_migration_links_payments_noted_by_the_dialog(conn):
    cid, (a, b, c) = _three(conn)
    other = add_customer(conn, "Khach E")
    add_payment(conn, cid, 7233, note=f"Thanh toán hóa đơn #{a}, #{c}")
    add_payment(conn, other, 10, note=f"Thanh toán hóa đơn #{b}")  # not their invoice
    add_payment(conn, cid, 5, note="tiền mặt")
    sql = (resources.files("shop.db") / "migrations" / "025_payment_invoices.sql").read_text(encoding="utf-8")
    conn.execute("DROP TABLE payment_invoices")
    conn.executescript(sql)
    assert sorted(r[0] for r in conn.execute("SELECT invoice_id FROM payment_invoices")) == [a, c]


def test_dialog_returns_the_ticked_invoices_and_reset_clears_them(conn, qapp):
    cid, (a, b, c) = _three(conn)
    dialog = PaymentDialog(unpaid=unpaid_invoices(conn, cid), debt=10564)
    assert dialog.values()["invoice_ids"] == []
    dialog.invoice_list.item(2).setCheckState(Qt.CheckState.Checked)
    values = dialog.values()
    assert (values["amount"], values["invoice_ids"]) == (4892, [c])
    add_payment(conn, cid, **values)
    assert _owed(conn, cid) == {a: 3331, b: 2341}
    reset_transactional_data(conn)
    assert conn.execute("SELECT COUNT(*) FROM payment_invoices").fetchone()[0] == 0
