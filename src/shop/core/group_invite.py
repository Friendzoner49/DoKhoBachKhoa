"""Bài "THƯ MỜI THƯỞNG MÓN" đăng vào nhóm cư dân, CHỈ khi chủ shop bấm nút trong
app (tab Món ăn → "📣 Đăng thư mời vào nhóm…"). Không có gì tự đăng.

Đi qua cùng Worker + Mã đồng bộ như đăng kênh (POST /group/post); Worker chỉ đăng
vào một nhóm cố định (secret DISH_GROUP_CHAT_ID), không nhận chat id từ app.
Ảnh gửi dạng bytes (không qua link) nên không phụ thuộc website đã cập nhật chưa.
"""
import base64
import json
import sqlite3
import urllib.error
import urllib.request
from datetime import date, time

from shop.core.channel_announce import AnnounceError
from shop.core.pricing import PUBLIC_MARKUP_PCT, sale_unit_price
from shop.core.products import get_product, option_siblings
from shop.core.stock import remaining

BOT_HANDLE = "@BachHoa705_bot"
SUPPLIER_NAME = "Cơm nhà Toli"
MAX_PHOTOS = 10  # Telegram album limit

_WEEKDAYS = ["Hai", "Ba", "Tư", "Năm", "Sáu", "Bảy", "Chủ nhật"]


def weekday_name(day: date) -> str:
    n = _WEEKDAYS[day.weekday()]
    return n if n == "Chủ nhật" else f"thứ {n}"


def format_deadline(sale_until: str, sale_until_time: str | None) -> str:
    """"8h sáng thứ Ba 15/12" (không có giờ: "hết ngày thứ Ba 15/12")."""
    day = date.fromisoformat(sale_until)
    when = f"{weekday_name(day)} {day.day}/{day.month}"
    if not sale_until_time:
        return f"hết ngày {when}"
    t = time.fromisoformat(sale_until_time)
    clock = f"{t.hour}h" + (f"{t.minute:02d}" if t.minute else "")
    part = "sáng" if t.hour < 12 else "trưa" if t.hour < 14 else "chiều" if t.hour < 18 else "tối"
    return f"{clock} {part} {when}"


def price_text(product: dict) -> str:
    price = sale_unit_price(product["cost_price"], PUBLIC_MARKUP_PCT, product.get("fixed_price"))
    unit = (product.get("unit") or "").strip()
    return f"{price:,.0f} ₽".replace(",", ".") + (f"/{unit}" if unit else "")


def dish_lines(conn: sqlite3.Connection, codes: list[str]) -> list[dict]:
    """Mỗi cỡ của mỗi món được chọn thành một dòng, không trùng mã."""
    seen: set[str] = set()
    out: list[dict] = []
    for code in codes:
        product = get_product(conn, code)
        if product is None:
            continue
        for s in option_siblings(conn, product):
            if s["code"] not in seen:
                seen.add(s["code"])
                out.append(s)
    return out


def build_invite(conn: sqlite3.Connection, codes: list[str]) -> str:
    lines = dish_lines(conn, codes)
    if not lines:
        raise AnnounceError("Chưa chọn món nào.")
    items = []
    for s in lines:
        left = remaining(conn, s)
        slots = f", {left} suất" if left is not None else ""
        # Only the plain name (the note under the name); the fancy name shows up in the app/website.
        shown = s.get("subtitle") or s.get("option_group") or s["name"]
        items.append(f"• **{shown}**: {price_text(s)}{slots}")
    deadlines = [s for s in lines if s.get("sale_until")]
    first = min(deadlines, key=lambda s: (s["sale_until"], s.get("sale_until_time") or "23:59"), default=None)
    deadline = format_deadline(first["sale_until"], first.get("sale_until_time")) if first else "………"
    return (
        "**THƯ MỜI THƯỞNG MÓN**\n"
        "Thưa đại gia đình cư dân Bách Khoa,\n\n"
        f"Nhờ voucher hỗ trợ từ {SUPPLIER_NAME}, các món đặt qua app Đồ Khô Bách Khoa được hưởng giá ưu đãi. "
        "Số suất có hạn:\n\n"
        + "\n".join(items)
        + f"\n\n**Hạn chót đặt món:** {deadline}\n"
        f"Quý khách vui lòng đặt món qua bot Telegram {BOT_HANDLE} và **nhập số điện thoại trong bot** "
        "để hoàn tất đặt đơn."
    )


def invite_photos(conn: sqlite3.Connection, codes: list[str], images_dir) -> list:
    """Một ảnh cho mỗi món (các cỡ cùng món chỉ lấy ảnh đầu tiên có), tối đa 10."""
    paths = []
    done_groups: set[str] = set()
    for code in codes:
        product = get_product(conn, code)
        if product is None:
            continue
        sibs = option_siblings(conn, product)
        key = product.get("option_group") if len(sibs) > 1 and product.get("option_group") else code
        if key in done_groups:
            continue
        done_groups.add(key)
        pick = next((s for s in sibs if s.get("image_filename")), None)
        if pick is not None and (images_dir / pick["image_filename"]).exists():
            paths.append(images_dir / pick["image_filename"])
    return paths[:MAX_PHOTOS]


def post_group_invite(worker_url: str, sync_secret: str, text: str, image_paths: list, timeout: float = 90.0) -> None:
    if not worker_url or not sync_secret:
        raise AnnounceError(
            'Chưa cài đặt đồng bộ: cần nhập Worker URL và Mã đồng bộ trước (tab "Đơn hàng online" → "Cài đặt đồng bộ…").'
        )
    images = [
        {"imageBase64": base64.b64encode(p.read_bytes()).decode("ascii"), "filename": p.name} for p in image_paths
    ]
    req = urllib.request.Request(
        worker_url.rstrip("/") + "/group/post",
        data=json.dumps({"text": text, "images": images}).encode("utf-8"),
        method="POST",
        headers={"X-Sync-Secret": sync_secret, "User-Agent": "ShopApp-GroupPost/1.0", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise AnnounceError("Mã đồng bộ không đúng. Kiểm tra lại Mã đồng bộ trong app và SYNC_SECRET trên Cloudflare.") from e
        if e.code == 502:
            raise AnnounceError(
                "Telegram từ chối bài này -- kiểm tra DISH_GROUP_CHAT_ID đúng nhóm chưa, và bot còn trong nhóm "
                "(có quyền gửi tin, gửi ảnh) không."
            ) from e
        raise AnnounceError(
            f"Bot trả về lỗi (HTTP {e.code}). Có thể chưa cài DISH_GROUP_CHAT_ID hoặc chưa deploy lại Worker (xem bot/README.md)."
        ) from e
    except urllib.error.URLError as e:
        raise AnnounceError("Không kết nối được tới bot. Kiểm tra mạng (có thể cần VPN nếu đang ở Nga) rồi thử lại.") from e
    except (TimeoutError, OSError) as e:
        raise AnnounceError(
            "Kết nối tới bot quá lâu -- CÓ THỂ BÀI ĐÃ ĐĂNG dù máy chưa kịp nhận phản hồi. "
            "Mở nhóm kiểm tra trước khi bấm đăng lại, tránh đăng trùng."
        ) from e
    except ValueError as e:
        raise AnnounceError("Bot chưa hỗ trợ đăng vào nhóm -- cần deploy lại Worker (xem bot/README.md).") from e
