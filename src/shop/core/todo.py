"""What is still waiting on the owner, for the "Việc cần làm" tab. Read-only,
from the local database: online orders are as of the last "Đồng bộ ngay"."""
import sqlite3

from shop.core.invoices import invoices_missing_dish_profit
from shop.core.online_orders import list_online_orders
from shop.core.products import list_products
from shop.core.supplier_invoices import list_invoices

ONLINE, SUPPLIER, PRODUCTS, INVOICES = "online", "supplier", "products", "invoices"
DISH_ONLINE, DISH_INVOICES = "dish_online", "dish_invoices"  # the "Món đặt trước" section


def _rub(amount: float) -> str:
    return f"{round(amount):,} ₽".replace(",", ".")


def _names(orders: list[dict]) -> str:
    return ", ".join(o["customer_label"] or f"#{o['id']}" for o in orders)


def todo_items(conn: sqlite3.Connection) -> list[dict]:
    """[{task, detail, target}], target = the tab where it gets done."""
    items = []

    def add(task, detail, target):
        items.append({"task": task, "detail": detail, "target": target})

    # Every pending order lands in exactly one of these groups.
    pending = list_online_orders(conn, status="cho_xu_ly")
    dishes = [o for o in pending if o["preorder"]]
    dry = [o for o in pending if not o["preorder"]]
    arrived = [o for o in dry if o["arrival_notified_at"]]
    waiting = [o for o in dry if not o["arrival_notified_at"]]
    unbatched = [o for o in waiting if o["batch_id"] is None]
    if dishes:
        add(f"{len(dishes)} đơn món đặt trước chờ lập hóa đơn", _names(dishes), DISH_ONLINE)
    if unbatched:
        add(f"{len(unbatched)} đơn đồ khô chưa chốt đợt", _names(unbatched), ONLINE)
    for batch_id in sorted({o["batch_id"] for o in waiting if o["batch_id"] is not None}):
        group = [o for o in waiting if o["batch_id"] == batch_id]
        add(f"Đợt #{batch_id}: {len(group)} đơn chưa báo hàng về", _names(group), ONLINE)
    if arrived:
        add(f"{len(arrived)} đơn đã báo hàng về, chưa lập hóa đơn", _names(arrived), ONLINE)

    for inv in list_invoices(conn):
        if inv["paid"]:
            continue
        amount = inv["total_amount"] or conn.execute(
            "SELECT COALESCE(SUM(raw_line_total), 0) FROM supplier_invoice_lines WHERE supplier_invoice_id = ?",
            (inv["id"],),
        ).fetchone()[0]
        add(
            f"Chưa trả hóa đơn nhà cung cấp số {inv['invoice_number'] or '(chưa đặt số)'}",
            f"{inv['invoice_date'] or '?'} — {_rub(amount) if amount else 'chưa có số tiền'}",
            SUPPLIER,
        )

    missing = invoices_missing_dish_profit(conn)
    if missing:
        add(
            f"{len(missing)} hóa đơn món chưa nhập lãi",
            ", ".join(f"#{i['id']} {i['customer']}" for i in missing),
            DISH_INVOICES,
        )

    for p in list_products(conn):
        # A pre-order dish is resold and has no cost price by design.
        if not p["cost_price"] and not p["sale_until"]:
            add(f"Thiếu giá vốn: {p['name']}", f"Mã {p['code']} — lợi nhuận món này đang tính sai", PRODUCTS)
    return items
