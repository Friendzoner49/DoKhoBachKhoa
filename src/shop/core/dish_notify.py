"""Tin nhắn riêng cho khách ĐÃ TỪNG MUA một món đặt trước, khi chủ shop đăng mở
bán món đó (số suất còn lại + hạn đặt). Đi qua cùng đường với "hàng đã về"
(POST /notify/arrival: Worker chỉ chuyển từng {chat_id, text}), nên không cần
deploy lại bot.

Riêng tư (CLAUDE.md mục 6): mỗi khách nhận một tin RIÊNG, chỉ nói về món đó,
không có tên/đơn của khách khác. Người nhận = chat đã đặt món này qua bot
(đơn online chưa huỷ) + chat đã liên kết với khách có hoá đơn món này.
"""
import json
import sqlite3
import urllib.error

from shop.core.channel_announce import SITE_BASE_URL, _format_date, _rub
from shop.core.products import option_siblings
from shop.core.stock import remaining
from shop.core.supplier_invoices import _worker_request


class DishNotifyError(Exception):
    """Vietnamese message safe to show directly in a QMessageBox."""


def past_buyer_chats(conn: sqlite3.Connection, codes: list[str]) -> list[str]:
    """Telegram chats that bought any of `codes` before, sorted, no duplicates."""
    if not codes:
        return []
    marks = ",".join("?" * len(codes))
    online = conn.execute(
        f"""SELECT DISTINCT o.telegram_chat_id FROM online_orders o
            JOIN online_order_lines l ON l.online_order_id = o.id
            WHERE l.code IN ({marks}) AND l.excluded = 0 AND o.status != 'da_huy'""",
        codes,
    ).fetchall()
    invoiced = conn.execute(
        f"""SELECT DISTINCT k.telegram_chat_id FROM telegram_customer_links k
            JOIN invoices i ON i.customer_id = k.customer_id
            JOIN invoice_lines l ON l.invoice_id = i.id
            WHERE l.product_code IN ({marks}) AND i.status != 'cancelled'""",
        codes,
    ).fetchall()
    return sorted({str(r[0]) for r in online + invoiced})


def build_dish_message(conn: sqlite3.Connection, product: dict, siblings: list[dict] | None = None) -> str:
    siblings = siblings or option_siblings(conn, product)
    title = product["option_group"] if len(siblings) > 1 and product.get("option_group") else product["name"]
    lines = [f"🍜 {title} đang mở bán!"]
    left_total = 0
    limited = False
    for s in siblings:
        left = remaining(conn, s)
        if left is not None:
            limited = True
            left_total += left
        label = (s.get("option_label") or s["name"]) if len(siblings) > 1 else ""
        extra = f" (còn {left} suất)" if left is not None and len(siblings) > 1 else ""
        lines.append(f"• {label + ': ' if label else ''}{_rub(s)}{extra}")
    if limited:
        lines.append(f"Số lượng có hạn: còn {left_total} suất.")
    if product.get("sale_until"):
        clock = product.get("sale_until_time")
        until = f"{clock} ngày" if clock else "hết ngày"
        lines.append(f"⏳ Nhận đặt đến {until} {_format_date(product['sale_until'])}")
    lines += ["", "Bạn đã từng đặt món này nên shop báo trước nhé.", f"🛒 Đặt hàng: {SITE_BASE_URL}"]
    return "\n".join(lines)


def notify_past_buyers(conn: sqlite3.Connection, product: dict, worker_url: str, sync_secret: str, chats: list[str] | None = None) -> tuple[int, int]:
    """Returns (đã gửi, không gửi được). Raises DishNotifyError on setup/network problems."""
    if not worker_url or not sync_secret:
        raise DishNotifyError(
            'Chưa cài đặt đồng bộ: cần nhập Worker URL và Mã đồng bộ trước (tab "Đơn hàng online" → "Cài đặt đồng bộ…").'
        )
    siblings = option_siblings(conn, product)
    if chats is None:
        chats = past_buyer_chats(conn, [s["code"] for s in siblings])
    if not chats:
        return 0, 0
    text = build_dish_message(conn, product, siblings)
    sent = failed = 0
    for i in range(0, len(chats), 40):  # Worker: tối đa ~50 lời gọi mỗi lần
        chunk = chats[i : i + 40]
        try:
            raw = _worker_request(
                worker_url, sync_secret, "/notify/arrival",
                {"messages": [{"chat_id": c, "text": text} for c in chunk]}, timeout=60.0,
            )
            data = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 403:
                raise DishNotifyError("Mã đồng bộ không đúng. Kiểm tra lại Mã đồng bộ trong app và SYNC_SECRET trên Cloudflare.") from e
            raise DishNotifyError(f"Bot trả về lỗi (HTTP {e.code}). Thử lại sau.") from e
        except urllib.error.URLError as e:
            raise DishNotifyError("Không kết nối được tới bot. Kiểm tra mạng (có thể cần VPN nếu đang ở Nga) rồi thử lại.") from e
        except (TimeoutError, OSError) as e:
            raise DishNotifyError("Kết nối tới bot quá lâu -- có thể một số tin đã gửi. Hỏi lại khách trước khi gửi lần nữa.") from e
        except ValueError as e:
            raise DishNotifyError("Bot chưa hỗ trợ gửi tin -- cần deploy lại Worker (xem bot/README.md).") from e
        results = data.get("results") if isinstance(data, dict) else None
        if results is None:
            raise DishNotifyError("Bot chưa hỗ trợ gửi tin -- cần deploy lại Worker (xem bot/README.md).")
        sent += sum(1 for r in results if r.get("ok"))
        failed += sum(1 for r in results if not r.get("ok"))
    return sent, failed
