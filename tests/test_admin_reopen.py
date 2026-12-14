"""Dishes reopened from the owner's phone (/mobanlai): what the app offers and how it books it."""
from datetime import datetime, timedelta

from shop.core import admin_payments
from shop.core.products import get_product, set_active, set_option, set_sale_until, upsert_product


def _closed_dish(conn, code="BG3", label="Set 3", group="Bánh giò"):
    upsert_product(conn, code, f"Bánh giò {label}", "set", 90, source="test")
    set_option(conn, code, group, label)
    set_sale_until(conn, code, "2020-01-01")


def _cmd(codes=("BG3", "BG5"), cmd_id="r:0:1:10:v1", limit=10):
    when = datetime.now().astimezone()
    deadline = when + timedelta(days=2)
    return {
        "id": cmd_id, "type": "reopen", "name": "Bánh giò", "codes": list(codes), "limit": limit,
        "sale_until": deadline.date().isoformat(), "sale_until_time": "20:00", "ts": int(when.timestamp() * 1000),
    }


def test_snapshot_groups_sizes_and_skips_hidden_and_open_dishes(conn):
    _closed_dish(conn, "BG3", "Set 3")
    _closed_dish(conn, "BG5", "Set 5")
    _closed_dish(conn, "HID", "Set 1", group="Ẩn")
    set_active(conn, "HID", False)  # not on the site: cannot be lit up live
    upsert_product(conn, "OPEN", "Xôi", "suat", 50, source="test")
    set_sale_until(conn, "OPEN", "2099-01-01")
    assert admin_payments.reopenable_snapshot(conn) == [
        {"name": "Bánh giò", "sizes": [{"code": "BG3", "name": "Set 3"}, {"code": "BG5", "name": "Set 5"}]}
    ]


def test_reopen_command_reopens_every_size_once(conn):
    _closed_dish(conn, "BG3", "Set 3")
    _closed_dish(conn, "BG5", "Set 5")
    cmd = _cmd()
    ok, text = admin_payments.apply_command(conn, cmd)
    assert ok and "Cập nhật website giá" in text
    for code in ("BG3", "BG5"):
        product = get_product(conn, code)
        assert product["sale_until"] == cmd["sale_until"] and product["stock_limit"] == 10 and product["in_stock"]
    assert admin_payments.apply_command(conn, cmd)[0]  # replay: same answer, nothing booked twice
    assert conn.execute("SELECT COUNT(*) FROM bot_commands_applied").fetchone()[0] == 1


def test_reopen_is_refused_when_the_app_already_reopened_it_or_the_dish_is_unknown(conn):
    _closed_dish(conn, "BG3", "Set 3")
    set_sale_until(conn, "BG3", "2099-01-01")  # the owner reopened it in the app meanwhile
    ok, text = admin_payments.apply_command(conn, _cmd(("BG3",)))
    assert not ok and "đã được mở bán lại" in text
    assert get_product(conn, "BG3")["sale_until"] == "2099-01-01"
    assert not admin_payments.apply_command(conn, _cmd(("NOPE",), "r:9"))[0]


def test_reopen_with_no_limit_keeps_the_dish_unlimited(conn):
    _closed_dish(conn, "BG3", "Set 3")
    assert admin_payments.apply_command(conn, _cmd(("BG3",), limit=None))[0]
    assert get_product(conn, "BG3")["stock_limit"] is None
