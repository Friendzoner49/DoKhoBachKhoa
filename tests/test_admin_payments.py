"""Payments the owner confirmed in the bot: booked once, re-checked against the app's own books."""
import json

from shop.core import admin_payments
from shop.core.customers import add_customer
from shop.core.invoices import add_custom_line, create_invoice, finalize_invoice
from shop.core.payments import add_payment, list_payments
from shop.core.summary import customer_debt, unpaid_invoices


def _invoice(conn, cid, amount):
    inv = create_invoice(conn, cid)
    add_custom_line(conn, inv, "Hàng", amount)
    finalize_invoice(conn, inv)
    return inv


def _cmd(cid, invoices, cmd_id="5:16:v1"):
    return {"id": cmd_id, "customer_id": cid, "invoices": [{"id": i, "amount": a} for i, a in invoices]}


def test_snapshot_lists_only_unpaid_invoices_of_real_customers(conn):
    a = add_customer(conn, "An")
    boss = add_customer(conn, "Chu", internal=True)
    paid, owed = _invoice(conn, a, 100), _invoice(conn, a, 250)
    add_payment(conn, a, 100, invoice_ids=[paid])
    _invoice(conn, boss, 999)
    assert admin_payments.debt_snapshot(conn) == [{"id": a, "name": "An", "invoices": [{"id": owed, "remaining": 250}]}]


def test_command_books_the_ticked_invoice_once(conn):
    a = add_customer(conn, "An")
    first, second = _invoice(conn, a, 450), _invoice(conn, a, 100)
    cmd = _cmd(a, [(first, 450)])
    ok, text = admin_payments.apply_command(conn, cmd)
    assert ok and "450" in text and "Còn nợ 100" in text
    assert [i["id"] for i in unpaid_invoices(conn, a)] == [second]
    again = admin_payments.apply_command(conn, cmd)  # retried pull / lost ack
    assert again[0] and len(list_payments(conn, a)) == 1
    assert customer_debt(conn, a) == 100


def test_stale_amount_is_refused_and_books_nothing(conn):
    a = add_customer(conn, "An")
    inv = _invoice(conn, a, 450)
    add_payment(conn, a, 200, invoice_ids=[inv])  # the owner already took 200 in the app
    ok, text = admin_payments.apply_command(conn, _cmd(a, [(inv, 450)]))
    assert not ok and "250" in text
    assert len(list_payments(conn, a)) == 1 and customer_debt(conn, a) == 250
    assert admin_payments.apply_command(conn, _cmd(a, [(inv, 450)]))[0] is False  # still refused, not retried


def test_unknown_internal_or_empty_commands_are_refused(conn):
    boss = add_customer(conn, "Chu", internal=True)
    assert not admin_payments.apply_command(conn, _cmd(404, [(1, 5)], "x1"))[0]
    assert not admin_payments.apply_command(conn, _cmd(boss, [(1, 5)], "x2"))[0]
    a = add_customer(conn, "An")
    assert not admin_payments.apply_command(conn, _cmd(a, [], "x3"))[0]


def test_pull_and_apply_acks_every_result(conn, monkeypatch):
    a = add_customer(conn, "An")
    inv = _invoice(conn, a, 90)
    sent = []

    def fake(url, secret, path, body=None, timeout=0):
        if path == "/sync/commands":
            return json.dumps({"commands": [_cmd(a, [(inv, 90)], "c1"), _cmd(404, [(1, 5)], "c2")]}).encode()
        sent.append(body)
        return b"{}"

    monkeypatch.setattr(admin_payments, "_worker_request", fake)
    assert admin_payments.pull_and_apply(conn, "https://w", "s") == 2
    assert [(r["id"], r["ok"]) for r in sent[0]["results"]] == [("c1", True), ("c2", False)]
    assert customer_debt(conn, a) == 0
