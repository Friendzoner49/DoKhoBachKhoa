"""Invoices the owner can send from the phone (12/12/2026, bot command /hoadon).

The app pushes the finalized, not-yet-sent invoices of customers with a linked Telegram chat
(text already built here, without the running debt: it may be sent hours later) to the Worker,
which sends them itself once the owner confirms in the bot -- so it works with the PC off.
The app later pulls which invoice ids went out and marks them (telegram_sent_at), exactly as
if it had sent them. Same SYNC_SECRET route family as the other app <-> Worker calls."""
import json
import sqlite3
from datetime import datetime, timezone

from shop.core import admin_payments
from shop.core.invoice_send import build_invoice_message, customer_chat_ids
from shop.core.supplier_invoices import _worker_request


def pending_invoice_snapshot(conn: sqlite3.Connection) -> list[dict]:
    """Finalized, unsent invoices of non-internal customers that have a linked chat."""
    rows = conn.execute(
        """
        SELECT i.id, i.customer_id, c.name,
               (SELECT COALESCE(SUM(l.line_total), 0) FROM invoice_lines l WHERE l.invoice_id = i.id)
        FROM invoices i JOIN customers c ON c.id = i.customer_id
        WHERE i.status = 'finalized' AND i.telegram_sent_at IS NULL AND NOT c.internal
        ORDER BY i.id DESC
        """
    ).fetchall()
    items = []
    for invoice_id, customer_id, name, total in rows:
        chats = customer_chat_ids(conn, customer_id)
        if chats:
            items.append({
                "id": invoice_id, "name": name, "total": total, "chat_ids": chats,
                "text": build_invoice_message(conn, invoice_id, with_debt=False),
            })
    return items


def push_snapshot(conn: sqlite3.Connection, worker_url: str, sync_secret: str, timeout: float = 8.0) -> int:
    raw = _worker_request(worker_url, sync_secret, "/sync/invoices", {"items": pending_invoice_snapshot(conn), "debts": admin_payments.debt_snapshot(conn),
         "reopenable": admin_payments.reopenable_snapshot(conn)}, timeout=timeout)
    return int(json.loads(raw.decode("utf-8")).get("stored", 0))


def pull_sent(conn: sqlite3.Connection, worker_url: str, sync_secret: str, timeout: float = 8.0) -> int:
    """Marks invoices the owner sent from the phone. Idempotent; returns how many were newly marked."""
    raw = _worker_request(worker_url, sync_secret, "/sync/invoice-sent", timeout=timeout)
    marked = 0
    for entry in json.loads(raw.decode("utf-8")).get("sent", []):
        stamp = datetime.fromtimestamp(entry["ts"] / 1000, timezone.utc).isoformat(timespec="seconds")
        cur = conn.execute(
            "UPDATE invoices SET telegram_sent_at = ? WHERE id = ? AND telegram_sent_at IS NULL", (stamp, int(entry["id"]))
        )
        marked += cur.rowcount
    conn.commit()
    return marked


def auto_step(conn: sqlite3.Connection, worker_url: str, sync_secret: str, timeout: float = 8.0) -> None:
    """Pull what was sent, then push the fresh list. Never raises: an old bot, no setting or a
    dropped VPN just means it is retried on the next call."""
    if not worker_url or not sync_secret:
        return
    for step in (
        lambda: admin_payments.pull_and_apply(conn, worker_url, sync_secret, timeout),  # money first, then the lists
        lambda: pull_sent(conn, worker_url, sync_secret, timeout),
        lambda: push_snapshot(conn, worker_url, sync_secret, timeout),
    ):
        try:
            step()
        except Exception:
            pass
