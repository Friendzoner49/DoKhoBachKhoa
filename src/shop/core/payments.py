"""Payments a customer has made against their running balance."""
import sqlite3
from datetime import date, datetime, timezone


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_payment(
    conn: sqlite3.Connection,
    customer_id: int,
    amount: int,
    paid_at: str | None = None,
    note: str | None = None,
    invoice_ids: list[int] | tuple = (),
) -> int:
    """`invoice_ids`: the invoices the customer is paying; none = the oldest debt first."""
    cur = conn.execute(
        "INSERT INTO payments (customer_id, amount, paid_at, note) VALUES (?, ?, ?, ?)",
        (customer_id, amount, paid_at or date.today().isoformat(), note),
    )
    conn.executemany(
        "INSERT INTO payment_invoices (payment_id, invoice_id) VALUES (?, ?)",
        [(cur.lastrowid, invoice_id) for invoice_id in invoice_ids],
    )
    conn.commit()
    return cur.lastrowid


def list_payments(conn: sqlite3.Connection, customer_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, amount, paid_at, note FROM payments WHERE customer_id = ? ORDER BY paid_at DESC, id DESC",
        (customer_id,),
    ).fetchall()
    cols = ["id", "amount", "paid_at", "note"]
    ticked: dict[int, set[int]] = {}
    for payment_id, invoice_id in conn.execute(
        "SELECT pi.payment_id, pi.invoice_id FROM payment_invoices pi "
        "JOIN payments p ON p.id = pi.payment_id WHERE p.customer_id = ?",
        (customer_id,),
    ):
        ticked.setdefault(payment_id, set()).add(invoice_id)
    return [{**dict(zip(cols, row)), "invoice_ids": ticked.get(row[0], set())} for row in rows]


def delete_payment(conn: sqlite3.Connection, payment_id: int) -> None:
    conn.execute("DELETE FROM payments WHERE id = ?", (payment_id,))
    conn.commit()
