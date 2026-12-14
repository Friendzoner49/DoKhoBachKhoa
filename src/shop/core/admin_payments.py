"""Payments the owner confirmed in the bot (/thanhtoan, 12/12/2026).

The ledger lives only here, so the bot just queues a command; this module pulls it, re-checks every
amount against the app's own books, books the payment exactly once (command id = primary key of
bot_commands_applied) and acks the result, which the Worker relays to the owner."""
import json
import sqlite3
from datetime import datetime, timezone

from shop.core.payments import add_payment
from shop.core.products import get_product
from shop.core.reopen import dishes_to_reopen, reopen_dishes
from shop.core.summary import customer_debt, unpaid_invoices
from shop.core.supplier_invoices import _worker_request


def _money(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def debt_snapshot(conn: sqlite3.Connection) -> list[dict]:
    """Customers with unpaid invoices, for the bot's /thanhtoan list (never internal customers)."""
    out = []
    for cid, name in conn.execute("SELECT id, name FROM customers WHERE NOT internal ORDER BY name").fetchall():
        invoices = [{"id": i["id"], "remaining": i["remaining"]} for i in unpaid_invoices(conn, cid)]
        if invoices:
            out.append({"id": cid, "name": name, "invoices": invoices})
    return out


def reopenable_snapshot(conn: sqlite3.Connection) -> list[dict]:
    """Published (active) dishes past their order deadline, one entry per dish (all its sizes), for
    /mobanlai. A dish that was hidden from the site cannot be lit up live, so it is not offered."""
    groups: dict[str, dict] = {}
    for p in dishes_to_reopen(conn):
        if not p["active"]:
            continue
        key = p["option_group"] or p["code"]
        entry = groups.setdefault(key, {"name": p["option_group"] or p["name"], "sizes": []})
        entry["sizes"].append({"code": p["code"], "name": p["option_label"] or p["name"]})
    return list(groups.values())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def apply_command(conn: sqlite3.Connection, cmd: dict) -> tuple[bool, str]:
    """Books one queued payment. Replaying a command returns its stored result without booking again."""
    cmd_id = str(cmd["id"])
    if cmd.get("type") == "reopen":
        return _apply_reopen(conn, cmd, cmd_id)
    done = conn.execute("SELECT result FROM bot_commands_applied WHERE id = ?", (cmd_id,)).fetchone()
    if done:
        return done[0].startswith("✅"), done[0]

    def reject(text: str) -> tuple[bool, str]:
        conn.execute("INSERT INTO bot_commands_applied (id, applied_at, result) VALUES (?, ?, ?)", (cmd_id, _now(), text))
        conn.commit()
        return False, text

    row = conn.execute("SELECT name, internal FROM customers WHERE id = ?", (cmd.get("customer_id"),)).fetchone()
    if row is None or row[1]:
        return reject("⚠️ Chưa ghi thanh toán: không tìm thấy khách này trong app.")
    name, customer_id = row[0], cmd["customer_id"]
    owed = {i["id"]: i["remaining"] for i in unpaid_invoices(conn, customer_id)}
    wanted = {int(i["id"]): int(i["amount"]) for i in cmd.get("invoices", [])}
    if not wanted:
        return reject("⚠️ Chưa ghi thanh toán: lệnh không có hóa đơn nào.")
    for invoice_id, amount in wanted.items():
        if owed.get(invoice_id) != amount:
            now_owed = owed.get(invoice_id, 0)
            return reject(
                f"⚠️ Chưa ghi thanh toán của {name}: hóa đơn #{invoice_id} trong app giờ còn nợ {_money(now_owed)} ₽ "
                f"(lệnh là {_money(amount)} ₽). Gõ /thanhtoan để chọn lại."
            )
    total = sum(wanted.values())
    text_note = "Ghi từ bot Telegram"
    # the applied row and the payment are committed together (add_payment commits)
    text = f"✅ Đã ghi: {name} trả {_money(total)} ₽ (hóa đơn {', '.join('#' + str(i) for i in wanted)})."
    conn.execute("INSERT INTO bot_commands_applied (id, applied_at, result) VALUES (?, ?, ?)", (cmd_id, _now(), text))
    add_payment(conn, customer_id, total, note=text_note, invoice_ids=list(wanted))
    debt = customer_debt(conn, customer_id)
    return True, text + (f" Còn nợ {_money(debt)} ₽." if debt > 0 else " Hết nợ.")


def _apply_reopen(conn: sqlite3.Connection, cmd: dict, cmd_id: str) -> tuple[bool, str]:
    done = conn.execute("SELECT result FROM bot_commands_applied WHERE id = ?", (cmd_id,)).fetchone()
    if done:
        return done[0].startswith("✅"), done[0]

    def finish(ok: bool, text: str) -> tuple[bool, str]:
        conn.execute("INSERT INTO bot_commands_applied (id, applied_at, result) VALUES (?, ?, ?)", (cmd_id, _now(), text))
        conn.commit()
        return ok, text

    name = cmd.get("name", "món")
    codes = [str(c) for c in cmd.get("codes", [])]
    closed = {d["code"] for d in dishes_to_reopen(conn)}
    if not codes or any(get_product(conn, c) is None for c in codes):
        return finish(False, f"⚠️ App chưa ghi việc mở bán lại {name}: không tìm thấy món trong app.")
    if not set(codes) <= closed:
        return finish(
            False,
            f"⚠️ App không ghi việc mở bán lại {name}: món này trong app đã được mở bán lại hoặc đổi rồi. "
            "Web có thể vẫn đang hiện theo bot; bấm \"Cập nhật website giá\" để web khớp với app.",
        )
    limit = cmd.get("limit")
    when = datetime.fromtimestamp(int(cmd["ts"]) / 1000).astimezone()  # the moment the owner confirmed
    try:
        reopen_dishes(conn, {c: limit for c in codes}, cmd["sale_until"], cmd.get("sale_until_time"), now=when)
    except ValueError as exc:
        return finish(False, f"⚠️ App không mở bán lại được {name}: {exc}")
    text = f"✅ Đã mở bán lại {name} trong app. Nhớ bấm \"Cập nhật website giá\" để web chính thức khớp."
    conn.execute("INSERT INTO bot_commands_applied (id, applied_at, result) VALUES (?, ?, ?)", (cmd_id, _now(), text))
    conn.commit()
    return True, text


def pull_and_apply(conn: sqlite3.Connection, worker_url: str, sync_secret: str, timeout: float = 8.0) -> int:
    raw = _worker_request(worker_url, sync_secret, "/sync/commands", timeout=timeout)
    commands = json.loads(raw.decode("utf-8")).get("commands", [])
    results = []
    for cmd in commands:
        ok, text = apply_command(conn, cmd)
        results.append({"id": cmd["id"], "ok": ok, "text": text})
    if results:
        try:  # stars for newly paid dishes, right away
            from shop.core.ratings import queue_paid_requests

            queue_paid_requests(conn)
        except Exception:
            pass
        _worker_request(worker_url, sync_secret, "/sync/commands/ack", {"results": results}, timeout=timeout)
    return len(results)
