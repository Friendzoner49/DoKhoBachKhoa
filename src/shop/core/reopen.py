""""Mở bán lại món" (29/11/2026): put finished pre-order dishes back on sale
with a new deadline and portion count, in one step instead of editing each size."""
import sqlite3
from datetime import datetime

from shop.core.products import (
    deadline_passed,
    get_product,
    list_products,
    order_deadline,
    set_active,
    set_in_stock,
    set_sale_until,
)
from shop.core.stock import set_stock_limit


def dishes_to_reopen(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    """Dishes past their order deadline, whether still shown, stopped or "Tạm
    hết hàng". Before the deadline it is still the same sale round (the portion
    count must carry on), so that is left to the status box and "Sửa". Sizes of
    one dish stay next to each other."""
    dishes = [p for p in list_products(conn, active_only=False) if deadline_passed(p, now)]
    return sorted(dishes, key=lambda p: ((p["option_group"] or p["name"]).casefold(), p["code"]))


def reopen_dishes(
    conn: sqlite3.Connection,
    limits: dict[str, int | None],
    sale_until: str,
    sale_until_time: str | None,
    now: datetime | None = None,
) -> None:
    """`limits`: code -> portions (None = unlimited). A dish whose old deadline
    had passed starts a new count (set_stock_limit's own rule)."""
    now = now or datetime.now().astimezone()
    if order_deadline({"sale_until": sale_until, "sale_until_time": sale_until_time}) <= now:
        raise ValueError("Hạn đặt mới đã qua rồi. Chọn ngày giờ muộn hơn.")
    for code, limit in limits.items():
        previous = get_product(conn, code)  # before any write
        set_active(conn, code, True)
        set_in_stock(conn, code, True)
        set_sale_until(conn, code, sale_until, sale_until_time)
        set_stock_limit(conn, code, limit, previous=previous, now=now)
