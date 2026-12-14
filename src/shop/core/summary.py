"""Per-customer debt and profit. Only finalized invoices count: a draft
is work in progress and shouldn't show up as money owed yet.

debt_owed   = opening_balance + sum(finalized invoice totals) - sum(payments)
profit      = sum over finalized invoices in range of invoice_profit()
"""
import sqlite3
from decimal import Decimal

from shop.core.invoices import get_lines, invoice_profit, list_invoices
from shop.core.online_orders import list_online_orders
from shop.core.payments import list_payments
from shop.core.pricing import round_rub


PAID = "✅ Đã thanh toán"
UNPAID = "❌ Chưa thanh toán"


def customer_debt(conn: sqlite3.Connection, customer_id: int) -> int:
    opening = conn.execute("SELECT opening_balance, internal FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if opening is None:
        raise ValueError(f"Unknown customer id: {customer_id}")
    if opening[1]:
        # "Dùng nội bộ" (the owner): always considered paid, never owes anything.
        return 0
    opening_balance = opening[0]

    invoiced = conn.execute(
        """
        SELECT COALESCE(SUM(l.line_total), 0)
        FROM invoice_lines l
        JOIN invoices i ON i.id = l.invoice_id
        WHERE i.customer_id = ? AND i.status = 'finalized'
        """,
        (customer_id,),
    ).fetchone()[0]

    paid = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE customer_id = ?",
        (customer_id,),
    ).fetchone()[0]

    return opening_balance + invoiced - paid


def customer_profit(conn: sqlite3.Connection, customer_id: int, date_from: str | None = None, date_to: str | None = None) -> int:
    total = 0
    for invoice in list_invoices(conn, customer_id=customer_id, status="finalized"):
        if date_from and invoice["invoice_date"] < date_from:
            continue
        if date_to and invoice["invoice_date"] > date_to:
            continue
        total += invoice_profit(conn, invoice["id"])
    return total


def all_customers_debt(conn: sqlite3.Connection) -> list[dict]:
    from shop.core.customers import list_customers

    return [
        {**c, "debt": customer_debt(conn, c["id"])}
        for c in list_customers(conn, active_only=False)
        if not c["internal"]
    ]


def total_customer_debt(conn: sqlite3.Connection) -> int:
    """Sum of every customer's current debt -- what customers collectively
    owe the shop right now. Used for the big dashboard number."""
    from shop.core.customers import list_customers

    return sum(customer_debt(conn, c["id"]) for c in list_customers(conn, active_only=False) if not c["internal"])


def total_profit(conn: sqlite3.Connection, date_from: str | None = None, date_to: str | None = None) -> int:
    """Profit across every customer's finalized invoices in range."""
    from shop.core.customers import list_customers

    return sum(
        customer_profit(conn, c["id"], date_from=date_from, date_to=date_to)
        for c in list_customers(conn, active_only=False)
        if not c["internal"]
    )


def _allocate(conn: sqlite3.Connection, customer_id: int, opening: int) -> tuple[list[dict], int]:
    """Spreads the customer's payments over what they owe. A payment ticked for
    invoices pays those invoices; money not tied to an invoice (including any
    excess, or what was ticked for an invoice since cancelled or reopened)
    settles the opening balance first, then invoices oldest first. Returns every
    finalized invoice with its `remaining`, and what is left of the opening balance."""
    invoices = []
    for invoice in sorted(list_invoices(conn, customer_id=customer_id, status="finalized"), key=lambda i: (i["invoice_date"], i["id"])):
        total = sum(
            r[0] for r in conn.execute("SELECT line_total FROM invoice_lines WHERE invoice_id = ?", (invoice["id"],))
        )
        invoices.append({"id": invoice["id"], "invoice_date": invoice["invoice_date"], "total": total, "remaining": total})

    pool = 0
    for payment in reversed(list_payments(conn, customer_id)):  # oldest first
        left = payment["amount"]
        for inv in invoices:
            if inv["id"] in payment["invoice_ids"]:
                take = min(left, max(inv["remaining"], 0))
                inv["remaining"] -= take
                left -= take
        pool += left

    # a negative total (discount only) or opening balance is credit, same as money paid
    for inv in invoices:
        if inv["remaining"] < 0:
            pool -= inv["remaining"]
            inv["remaining"] = 0
    if opening < 0:
        pool -= opening
    opening_left = max(opening, 0)
    take = min(pool, opening_left)
    opening_left -= take
    pool -= take
    for inv in invoices:
        take = min(pool, inv["remaining"])
        inv["remaining"] -= take
        pool -= take
    return invoices, opening_left


def unpaid_invoices(conn: sqlite3.Connection, customer_id: int) -> list[dict]:
    """The customer's finalized invoices that still carry an unpaid amount, oldest
    first (see _allocate). `remaining` is what is still owed on that invoice (a
    partly paid one shows only its rest) -- lets the owner record "customer paid
    invoice #12" without typing odd amounts. An internal customer never owes
    anything."""
    row = conn.execute("SELECT opening_balance, internal FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if row is None or row[1]:
        return []
    return [inv for inv in _allocate(conn, customer_id, row[0])[0] if inv["remaining"] > 0]


def customer_debt_split(conn: sqlite3.Connection, customer_id: int) -> dict:
    """The customer's debt split into pre-order dishes ("dish") and dry goods ("grocery");
    dish + grocery == customer_debt always. Payments are spread by _allocate (ticked invoices
    first, then oldest first); an invoice's unpaid rest is shared between its dish lines
    (`is_dish`) and the others in proportion to their totals. The opening balance and any
    overpayment count as dry goods."""
    total = customer_debt(conn, customer_id)
    dish = 0
    for inv in unpaid_invoices(conn, customer_id):
        dish_total = conn.execute(
            "SELECT COALESCE(SUM(line_total), 0) FROM invoice_lines WHERE invoice_id = ? AND is_dish", (inv["id"],)
        ).fetchone()[0]
        if inv["total"] > 0 and dish_total > 0:
            dish += inv["remaining"] if dish_total >= inv["total"] else round_rub(Decimal(inv["remaining"]) * dish_total / inv["total"])
    return {"dish": dish, "grocery": total - dish, "total": total}


def invoice_remaining(conn: sqlite3.Connection) -> dict[int, int]:
    """What is still owed on each invoice, every customer; an invoice that is
    not listed is paid in full (or doesn't count: draft, cancelled, internal)."""
    return {
        inv["id"]: inv["remaining"]
        for (customer_id,) in conn.execute("SELECT id FROM customers").fetchall()
        for inv in unpaid_invoices(conn, customer_id)
    }


def payment_label(total: int, remaining: int) -> str:
    if remaining <= 0:
        return PAID
    if remaining >= total:
        return UNPAID
    return f"◐ Còn thiếu {remaining:,} ₽".replace(",", ".")


def _items_text(lines: list[dict], name_key: str) -> str:
    return ", ".join(f"{l[name_key]} x{l['qty']:g}" for l in lines)


def customer_ledger(conn: sqlite3.Connection, customer_id: int) -> dict:
    """Where this customer's debt comes from. `rows` is the opening balance,
    then finalized invoices and payments oldest first with a running balance
    (the last one equals customer_debt), then what does NOT count yet or any
    more: drafts, cancelled invoices, online orders still waiting for an
    invoice. An internal customer has no balance."""
    opening, internal = conn.execute(
        "SELECT opening_balance, internal FROM customers WHERE id = ?", (customer_id,)
    ).fetchone()
    unpaid = {i["id"]: i for i in unpaid_invoices(conn, customer_id)}

    def row(kind, day, ref_id, text, amount=None, status="", balance=None):
        return {"kind": kind, "date": (day or "")[:10], "id": ref_id, "text": text,
                "amount": amount, "status": status, "balance": balance}

    counted, other = [], []
    for inv in list_invoices(conn, customer_id=customer_id):
        lines = get_lines(conn, inv["id"])
        total = sum(l["line_total"] for l in lines)
        entry = row("invoice", inv["invoice_date"], inv["id"], _items_text(lines, "product_name_snapshot"), total)
        if inv["status"] == "finalized":
            if not internal:
                entry["status"] = payment_label(total, unpaid.get(inv["id"], {}).get("remaining", 0))
            counted.append(entry)
        else:
            entry["kind"] = inv["status"]  # "draft" / "cancelled"
            entry["status"] = "Nháp, chưa tính nợ" if inv["status"] == "draft" else "Đã hủy, không tính nợ"
            other.append(entry)
    payments = list_payments(conn, customer_id)
    for p in payments:
        counted.append(row("payment", p["paid_at"], p["id"], p["note"] or "", p["amount"]))
    # same day: the invoice comes before the money paid for it
    counted.sort(key=lambda e: (e["date"], e["kind"] == "payment", e["id"]))
    other.sort(key=lambda e: (e["date"], e["id"]))
    if opening:
        entry = row("opening", "", None, "Nợ có từ trước khi dùng app", opening)
        if not internal and opening > 0:
            entry["status"] = payment_label(opening, _allocate(conn, customer_id, opening)[1])
        counted.insert(0, entry)

    balance = 0
    for entry in counted:
        balance += -entry["amount"] if entry["kind"] == "payment" else entry["amount"]
        entry["balance"] = None if internal else balance

    chats = {
        r[0] for r in conn.execute(
            "SELECT telegram_chat_id FROM telegram_customer_links WHERE customer_id = ?", (customer_id,)
        )
    }
    for order in reversed(list_online_orders(conn, status="cho_xu_ly")):
        if order["telegram_chat_id"] in chats:
            lines = [l for l in order["lines"] if not l["excluded"]]
            other.append(row("online", order["placed_at"], order["id"], _items_text(lines, "name_at_order"),
                             order["total_estimated"], "Đơn online chờ lập hóa đơn, chưa tính nợ"))

    return {
        "internal": bool(internal),
        "opening": opening,
        "invoiced": sum(e["amount"] for e in counted if e["kind"] == "invoice"),
        "paid": sum(p["amount"] for p in payments),
        "debt": customer_debt(conn, customer_id),
        "rows": counted + other,
    }
