"""Star ratings for pre-order dishes (12/12/2026).

Who may rate: a customer whose Telegram chat is linked (telegram_customer_links)
and who has a finalized AND fully paid invoice line for the dish (the owner confirmed
the payment in the app). The app queues the request for 30-60 minutes later, never at
night (see schedule_time), and hands it to the Worker, whose cron sends it. Each
(dish, chat) is asked once. The Worker only accepts a star tap from a chat it was asked; the app
pulls the votes (/sync/ratings) and publishes ONLY average + count per dish -- never
a chat id or a name.

A dish = all sizes sharing option_group; its key is the lowest product code of the
group (short, fits Telegram's 64-byte callback_data).
"""
import json
import random
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from shop.core.online_orders import SyncError, fetch_sync_json
from shop.core.products import list_products
from shop.core.summary import invoice_remaining

SHOP_UTC_OFFSET = timedelta(hours=3)  # Saint Petersburg has no daylight saving
DELAY_MIN, DELAY_MAX = 30, 60  # minutes after the payment is confirmed
EARLIEST_HOUR = 8  # no message before 08:00 shop time
LATEST = (21, 50)  # the Worker's cron ticks every 10 minutes: nothing is sent after 22:00

_CHUNK = 40  # Workers free tier: 50 subrequests per call


class RatingError(Exception):
    """Vietnamese message safe for a QMessageBox."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dish_keys(conn: sqlite3.Connection) -> dict[str, dict]:
    """code -> {"key", "name"} for every pre-order dish (active or not)."""
    dishes = [p for p in list_products(conn, active_only=False) if p["sale_until"]]
    by_group: dict[str, list[dict]] = {}
    for p in dishes:
        by_group.setdefault(p["option_group"] or p["code"], []).append(p)
    out = {}
    for group, members in by_group.items():
        first = min(members, key=lambda p: p["code"])
        name = group if len(members) > 1 or first["option_group"] else first["name"]
        for p in members:
            out[p["code"]] = {"key": first["code"], "name": name}
    return out


def pending_requests(conn: sqlite3.Connection) -> list[dict]:
    """One entry per (dish, linked chat) that bought the dish on a finalized invoice that is
    fully PAID, and was never queued or asked. Internal customers never pay, so never rate.
    Sorted by dish then customer."""
    keys = dish_keys(conn)
    if not keys:
        return []
    owed = invoice_remaining(conn)
    rows = [
        (chat, name, code)
        for chat, name, code, invoice_id in conn.execute(
            """
            SELECT DISTINCT l.telegram_chat_id, c.name, il.product_code, i.id
            FROM telegram_customer_links l
            JOIN customers c ON c.id = l.customer_id AND c.internal = 0
            JOIN invoices i ON i.customer_id = c.id AND i.status = 'finalized'
            JOIN invoice_lines il ON il.invoice_id = i.id
            """
        ).fetchall()
        if owed.get(invoice_id, 0) <= 0
    ]
    asked = {(r[0], r[1]) for r in conn.execute("SELECT dish_key, telegram_chat_id FROM dish_rating_prompts")}
    asked |= {(r[0], r[1]) for r in conn.execute("SELECT dish_key, telegram_chat_id FROM dish_rating_queue")}
    seen, out = set(), []
    for chat_id, customer, code in rows:
        info = keys.get(code)
        if info is None or (info["key"], chat_id) in asked or (info["key"], chat_id) in seen:
            continue
        seen.add((info["key"], chat_id))
        out.append({"dish_key": info["key"], "dish_name": info["name"], "telegram_chat_id": chat_id, "customer": customer})
    return sorted(out, key=lambda r: (r["dish_name"].casefold(), r["customer"].casefold()))


def schedule_time(now: datetime, rng: random.Random | None = None) -> datetime:
    """When to send: 30-60 minutes after `now`; if that lands at night (before 08:00 or
    after 21:50 shop time) it moves to 08:00 -- the same morning or the next one. UTC in, UTC out."""
    rng = rng or random
    at = now + timedelta(minutes=rng.randint(DELAY_MIN, DELAY_MAX))
    local = at + SHOP_UTC_OFFSET
    if (local.hour, local.minute) > LATEST:
        local = (local + timedelta(days=1)).replace(hour=EARLIEST_HOUR, minute=0, second=0, microsecond=0)
    elif local.hour < EARLIEST_HOUR:
        local = local.replace(hour=EARLIEST_HOUR, minute=0, second=0, microsecond=0)
    return (local - SHOP_UTC_OFFSET).replace(microsecond=0)


_BASELINE_KEY = "rating_auto_baseline_done"


def queue_paid_requests(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Call after every payment is recorded (and on sync): queues a rating request for each
    newly paid (dish, chat). The FIRST ever call only records what was already paid as
    "baseline" so switching the feature on never messages customers about old orders.
    Returns how many requests were queued."""
    now = now or datetime.now(timezone.utc)
    pending = pending_requests(conn)
    first = conn.execute("SELECT 1 FROM shop_meta WHERE key = ?", (_BASELINE_KEY,)).fetchone() is None
    if first:
        conn.execute("INSERT INTO shop_meta (key, value) VALUES (?, ?)", (_BASELINE_KEY, _now()))
    queued = 0
    for p in pending:
        if first:
            conn.execute(
                "INSERT OR IGNORE INTO dish_rating_queue (dish_key, telegram_chat_id, dish_name, send_at, pushed_at) VALUES (?, ?, ?, '', 'baseline')",
                (p["dish_key"], p["telegram_chat_id"], p["dish_name"]),
            )
            continue
        conn.execute(
            "INSERT OR IGNORE INTO dish_rating_queue (dish_key, telegram_chat_id, dish_name, send_at) VALUES (?, ?, ?, ?)",
            (p["dish_key"], p["telegram_chat_id"], p["dish_name"], schedule_time(now).isoformat()),
        )
        queued += 1
    conn.commit()
    return queued


def push_queue(conn: sqlite3.Connection, worker_url: str, sync_secret: str, timeout: float = 30.0) -> int:
    """Hands every queued request that the Worker doesn't have yet to the Worker (it stores
    them and its cron sends each at its time). A chat counts as "asked" from here on, so the
    votes it sends back are accepted. Returns how many were accepted. Silent if there is
    nothing to push; RatingError if the Worker can't be reached (retried on the next call)."""
    rows = conn.execute(
        "SELECT dish_key, telegram_chat_id, dish_name, send_at FROM dish_rating_queue WHERE pushed_at IS NULL ORDER BY send_at"
    ).fetchall()
    if not rows:
        return 0
    if not worker_url or not sync_secret:
        raise RatingError('Chưa cài đặt đồng bộ: cần nhập Worker URL và Mã đồng bộ trước ("Cài đặt đồng bộ…").')
    done = 0
    for start in range(0, len(rows), _CHUNK):
        chunk = rows[start : start + _CHUNK]
        body = json.dumps(
            {"jobs": [{"dish_key": k, "chat_id": c, "dish_name": n, "send_at": t} for k, c, n, t in chunk]}
        ).encode("utf-8")
        req = urllib.request.Request(
            worker_url.rstrip("/") + "/notify/rating",
            data=body,
            method="POST",
            headers={"X-Sync-Secret": sync_secret, "User-Agent": "ShopApp-Rating/1.0", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 403:
                raise RatingError("Mã đồng bộ không đúng. Kiểm tra lại Mã đồng bộ trong app và SYNC_SECRET trên Cloudflare.") from e
            raise RatingError(f"Bot trả về lỗi (HTTP {e.code}). Thử lại sau.") from e
        except urllib.error.URLError as e:
            raise RatingError("Không kết nối được tới bot. Kiểm tra mạng (có thể cần VPN) rồi thử lại.") from e
        except (TimeoutError, OSError) as e:
            raise RatingError("Kết nối tới bot quá lâu, thử lại sau.") from e
        except ValueError as e:
            raise RatingError("Bot chưa hỗ trợ đánh giá sao -- cần deploy lại bot (xem bot/README.md).") from e
        if not isinstance(data, dict) or "results" not in data:
            raise RatingError("Bot chưa hỗ trợ đánh giá sao -- cần deploy lại bot (xem bot/README.md).")
        ok = {(str(x.get("chat_id")), x.get("dish_key")) for x in data["results"] if x.get("ok")}
        for k, c, n, t in chunk:
            if (str(c), k) in ok:
                conn.execute("UPDATE dish_rating_queue SET pushed_at = ? WHERE dish_key = ? AND telegram_chat_id = ?", (_now(), k, c))
                conn.execute(
                    "INSERT OR REPLACE INTO dish_rating_prompts (dish_key, telegram_chat_id, sent_at) VALUES (?, ?, ?)", (k, c, t)
                )
                done += 1
        conn.commit()
    return done


def auto_step(conn: sqlite3.Connection, worker_url: str, sync_secret: str, timeout: float = 8.0) -> None:
    """The whole automatic cycle, safe to call anywhere (after a payment, on sync): queue newly
    paid dishes, hand the queue to the Worker, pull the votes. Never raises -- a missing
    Worker setting, an old bot or a dropped VPN just means it is retried on the next call."""
    try:
        queue_paid_requests(conn)
    except Exception:
        return
    if not worker_url or not sync_secret:
        return
    from shop.core import admin_invoices  # the owner's phone list of invoices to send rides on the same trigger

    for step in (
        lambda: push_queue(conn, worker_url, sync_secret, timeout),
        lambda: sync_ratings(conn, worker_url, sync_secret, timeout),
        lambda: admin_invoices.auto_step(conn, worker_url, sync_secret, timeout),
    ):
        try:
            step()
        except Exception:
            pass


def sync_ratings(conn: sqlite3.Connection, worker_url: str, sync_secret: str, timeout: float = 10.0) -> int:
    """Pulls every vote (small data) and upserts it. Only votes from a chat that was asked
    are kept. Returns how many rows are new or changed."""
    data = fetch_sync_json(
        worker_url, sync_secret, "/sync/ratings", None, timeout,
        "Không đọc được phản hồi từ bot (không phải JSON) -- có thể do VPN hoặc mạng. Thử lại sau.",
    )
    changed = _sync_comments(conn, data.get("comments", []))
    for r in data.get("ratings", []):
        key, chat, stars = r.get("dish_key"), str(r.get("chat_id")), r.get("stars")
        if not key or not isinstance(stars, int) or not 1 <= stars <= 5:
            continue
        if conn.execute("SELECT 1 FROM dish_rating_prompts WHERE dish_key = ? AND telegram_chat_id = ?", (key, chat)).fetchone() is None:
            continue
        old = conn.execute("SELECT stars FROM dish_ratings WHERE dish_key = ? AND telegram_chat_id = ?", (key, chat)).fetchone()
        if old and old[0] == stars:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO dish_ratings (dish_key, telegram_chat_id, stars, rated_at) VALUES (?, ?, ?, ?)",
            (key, chat, stars, r.get("rated_at") or _now()),
        )
        changed += 1
    conn.commit()
    return changed


MAX_COMMENT_CHARS = 300


def _sync_comments(conn: sqlite3.Connection, comments) -> int:
    """Upserts comments from the Worker. Only a chat that was asked about the dish (= bought
    it) is accepted. The owner's "hidden" flag is never touched by a sync."""
    changed = 0
    for c in comments if isinstance(comments, list) else []:
        if not isinstance(c, dict):
            continue
        key, chat = c.get("dish_key"), str(c.get("chat_id"))
        text = " ".join(str(c.get("text") or "").split())[:MAX_COMMENT_CHARS]
        name = " ".join(str(c.get("name") or "").split())[:40]
        if not key or not text or not name:
            continue
        if conn.execute("SELECT 1 FROM dish_rating_prompts WHERE dish_key = ? AND telegram_chat_id = ?", (key, chat)).fetchone() is None:
            continue
        anon = 1 if c.get("anon") else 0
        old = conn.execute(
            "SELECT comment, anonymous, display_name FROM dish_comments WHERE dish_key = ? AND telegram_chat_id = ?", (key, chat)
        ).fetchone()
        if old and tuple(old) == (text, anon, name):
            continue
        conn.execute(
            """
            INSERT INTO dish_comments (dish_key, telegram_chat_id, comment, anonymous, display_name, commented_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (dish_key, telegram_chat_id) DO UPDATE SET
                comment = excluded.comment, anonymous = excluded.anonymous,
                display_name = excluded.display_name, commented_at = excluded.commented_at
            """,
            (key, chat, text, anon, name, c.get("at") or _now()),
        )
        changed += 1
    return changed


def set_comment_hidden(conn: sqlite3.Connection, dish_key: str, chat_id: str, hidden: bool) -> None:
    conn.execute(
        "UPDATE dish_comments SET hidden = ? WHERE dish_key = ? AND telegram_chat_id = ?", (1 if hidden else 0, dish_key, chat_id)
    )
    conn.commit()


def public_comments(conn: sqlite3.Connection, limit: int = 30) -> dict[str, list[dict]]:
    """dish_key -> newest-first visible comments: name, stars (or None), text, date. NEVER a chat id."""
    rows = conn.execute(
        """
        SELECT c.dish_key, c.display_name, r.stars, c.comment, substr(c.commented_at, 1, 10)
        FROM dish_comments c
        LEFT JOIN dish_ratings r ON r.dish_key = c.dish_key AND r.telegram_chat_id = c.telegram_chat_id
        WHERE c.hidden = 0
        ORDER BY c.commented_at DESC
        """
    ).fetchall()
    out: dict[str, list[dict]] = {}
    for key, name, stars, text, day in rows:
        bucket = out.setdefault(key, [])
        if len(bucket) < limit:
            entry = {"name": name, "text": text, "date": day}
            if stars:
                entry["stars"] = stars
            bucket.append(entry)
    return out


def rating_summary(conn: sqlite3.Connection) -> dict[str, dict]:
    """dish_key -> {"avg": 4.5, "count": 3}. Aggregates only."""
    rows = conn.execute("SELECT dish_key, AVG(stars), COUNT(*) FROM dish_ratings GROUP BY dish_key").fetchall()
    return {k: {"avg": round(a, 1), "count": n} for k, a, n in rows}
