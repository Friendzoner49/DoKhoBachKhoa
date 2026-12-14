"""Invoices the owner sends from the phone (/hoadon): what the app pushes, and what it marks."""
import json

from shop.core import admin_invoices
from shop.core.customers import add_customer
from shop.core.invoices import add_custom_line, create_invoice, finalize_invoice
from shop.core.online_orders import link_customer


def _invoice(conn, cid, amount=100, finalize=True):
    inv = create_invoice(conn, cid)
    add_custom_line(conn, inv, "Hàng", amount)
    if finalize:
        finalize_invoice(conn, inv)
    return inv


def test_snapshot_has_only_finalized_unsent_invoices_of_linked_customers(conn):
    linked = add_customer(conn, "Linked")
    link_customer(conn, "555", linked)
    unlinked = add_customer(conn, "Unlinked")
    internal = add_customer(conn, "Chu", internal=True)
    link_customer(conn, "777", internal)
    good = _invoice(conn, linked, 450)
    sent = _invoice(conn, linked, 10)
    conn.execute("UPDATE invoices SET telegram_sent_at = '2026-12-01T00:00:00' WHERE id = ?", (sent,))
    _invoice(conn, linked, 20, finalize=False)
    _invoice(conn, unlinked)
    _invoice(conn, internal)
    items = admin_invoices.pending_invoice_snapshot(conn)
    assert [i["id"] for i in items] == [good]
    assert items[0]["chat_ids"] == ["555"] and items[0]["total"] == 450
    assert "Công nợ hiện tại" not in items[0]["text"] and "450" in items[0]["text"]


def test_pull_sent_marks_once_and_never_overwrites(conn, monkeypatch):
    cid = add_customer(conn, "A")
    first, second = _invoice(conn, cid), _invoice(conn, cid)
    conn.execute("UPDATE invoices SET telegram_sent_at = '2026-12-01T00:00:00' WHERE id = ?", (second,))
    body = json.dumps({"sent": [{"id": first, "ts": 1765500000000}, {"id": second, "ts": 1765500000000}]}).encode()
    monkeypatch.setattr(admin_invoices, "_worker_request", lambda *a, **k: body)
    assert admin_invoices.pull_sent(conn, "https://w", "s") == 1
    assert admin_invoices.pull_sent(conn, "https://w", "s") == 0  # idempotent
    stamps = dict(conn.execute("SELECT id, telegram_sent_at FROM invoices"))
    assert stamps[first].startswith("2025-12") and stamps[second] == "2026-12-01T00:00:00"


def test_auto_step_never_raises(conn, monkeypatch):
    def boom(*a, **k):
        raise OSError("VPN down")

    monkeypatch.setattr(admin_invoices, "_worker_request", boom)
    admin_invoices.auto_step(conn, "https://w", "s")
    admin_invoices.auto_step(conn, "", "")
