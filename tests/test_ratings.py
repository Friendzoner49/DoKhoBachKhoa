"""Planned dates + star ratings for pre-order dishes (12/12/2026)."""
import json
from datetime import date, timedelta

import pytest

from shop.core import ratings
from shop.core.customers import add_customer
from shop.core.invoices import add_line, create_invoice, finalize_invoice
from shop.core.online_orders import link_customer
from shop.core.products import set_sale_until, set_option, upsert_product
from shop.tools.export_public import build_payload


def _dish(conn, code, group=None, label=None, name=None):
    upsert_product(conn, code, name or code, "suat", 100, source="test")
    set_sale_until(conn, code, "2026-11-25")
    if group:
        set_option(conn, code, group, label)


def _bought(conn, chat_id, customer, code, finalize=True):
    cid = add_customer(conn, customer)
    link_customer(conn, chat_id, cid)
    inv = create_invoice(conn, cid)
    add_line(conn, inv, code, 1)
    if finalize:
        finalize_invoice(conn, inv)
    return cid


class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False



def _pay(conn, cid, amount):
    from shop.core.payments import add_payment

    add_payment(conn, cid, amount)


def test_only_fully_paid_dish_invoices_of_linked_chats_qualify(conn):
    _dish(conn, "BG03", group="Bánh gối", label="3 chiếc")
    _dish(conn, "BG05", group="Bánh gối", label="5 chiếc")
    an = _bought(conn, "111", "An", "BG03")  # unpaid
    binh = _bought(conn, "222", "Bình", "BG05")
    _bought(conn, "333", "Chi", "BG05", finalize=False)  # draft
    assert ratings.pending_requests(conn) == []
    _pay(conn, binh, 10_000)
    reqs = ratings.pending_requests(conn)
    assert [(r["telegram_chat_id"], r["dish_key"], r["dish_name"]) for r in reqs] == [("222", "BG03", "Bánh gối")]
    del an


def test_schedule_time_is_30_to_60_minutes_later_and_never_at_night():
    from datetime import datetime, timedelta, timezone
    import random

    rng = random.Random(1)
    day = datetime(2026, 12, 12, 7, 0, tzinfo=timezone.utc)  # 10:00 in Saint Petersburg
    for _ in range(50):
        at = ratings.schedule_time(day, rng)
        assert timedelta(minutes=30) <= at - day <= timedelta(minutes=60)
    # 21:10 shop time + 30..60 min = 21:40..22:10 -> after 21:50 goes to 08:00 next day, else stays
    late = datetime(2026, 12, 12, 18, 10, tzinfo=timezone.utc)
    outcomes = {ratings.schedule_time(late, random.Random(s)) for s in range(40)}
    assert outcomes <= {late + timedelta(minutes=m) for m in range(30, 41)} | {datetime(2026, 12, 13, 5, 0, tzinfo=timezone.utc)}
    assert datetime(2026, 12, 13, 5, 0, tzinfo=timezone.utc) in outcomes  # 08:00 next day
    # 23:30 shop time -> 08:00 next morning; 03:00 shop time -> 08:00 the same morning
    assert ratings.schedule_time(datetime(2026, 12, 12, 20, 30, tzinfo=timezone.utc), random.Random(0)) == datetime(2026, 12, 13, 5, 0, tzinfo=timezone.utc)
    assert ratings.schedule_time(datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc), random.Random(0)) == datetime(2026, 12, 12, 5, 0, tzinfo=timezone.utc)


def test_first_run_only_sets_a_baseline_then_new_payments_are_queued_once_and_pushed(conn, monkeypatch):
    from datetime import datetime, timezone

    _dish(conn, "XOI1", name="Xôi xéo")
    old = _bought(conn, "111", "An", "XOI1")
    _pay(conn, old, 10_000)  # paid BEFORE the feature was on
    now = datetime(2026, 12, 12, 7, 0, tzinfo=timezone.utc)
    assert ratings.queue_paid_requests(conn, now) == 0  # baseline: never asked
    assert ratings.pending_requests(conn) == []
    new = _bought(conn, "222", "Bình", "XOI1")
    assert ratings.queue_paid_requests(conn, now) == 0  # not paid yet
    _pay(conn, new, 10_000)
    assert ratings.queue_paid_requests(conn, now) == 1
    assert ratings.queue_paid_requests(conn, now) == 0  # once only
    row = conn.execute("SELECT dish_key, telegram_chat_id, dish_name, send_at, pushed_at FROM dish_rating_queue WHERE pushed_at IS NULL").fetchall()
    assert [r[:3] for r in row] == [("XOI1", "222", "Xôi xéo")]

    seen = {}

    def fake(req, timeout=None):
        seen["body"] = json.loads(req.data)
        return _Resp({"results": [{"chat_id": "222", "dish_key": "XOI1", "ok": True}]})

    monkeypatch.setattr("urllib.request.urlopen", fake)
    assert ratings.push_queue(conn, "https://w.test", "s") == 1
    assert seen["body"]["jobs"][0]["send_at"] == row[0][3] and seen["body"]["jobs"][0]["dish_name"] == "Xôi xéo"
    assert ratings.push_queue(conn, "https://w.test", "s") == 0  # nothing left to push
    assert conn.execute("SELECT COUNT(*) FROM dish_rating_prompts WHERE telegram_chat_id = '222'").fetchone()[0] == 1


def test_a_failed_push_stays_queued_for_the_next_try(conn, monkeypatch):
    import urllib.error
    from datetime import datetime, timezone

    _dish(conn, "XOI1")
    ratings.queue_paid_requests(conn)  # baseline (nothing to do)
    cid = _bought(conn, "111", "An", "XOI1")
    _pay(conn, cid, 10_000)
    assert ratings.queue_paid_requests(conn, datetime(2026, 12, 12, 7, 0, tzinfo=timezone.utc)) == 1

    def boom(req, timeout=None):
        raise urllib.error.URLError("vpn down")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    with pytest.raises(ratings.RatingError):
        ratings.push_queue(conn, "https://w.test", "s")
    assert conn.execute("SELECT COUNT(*) FROM dish_rating_queue WHERE pushed_at IS NULL").fetchone()[0] == 1


def test_sync_keeps_only_asked_chats_overwrites_and_exports_aggregates_only(conn, monkeypatch):
    _dish(conn, "XOI1", name="Xôi xéo")
    _bought(conn, "111", "An", "XOI1")
    _bought(conn, "222", "Bình", "XOI1")
    conn.executemany(
        "INSERT INTO dish_rating_prompts VALUES ('XOI1', ?, '2026-12-01T00:00:00+00:00')", [("111",), ("222",)]
    )
    payload = {"ratings": [
        {"dish_key": "XOI1", "chat_id": "111", "stars": 5},
        {"dish_key": "XOI1", "chat_id": "222", "stars": 4},
        {"dish_key": "XOI1", "chat_id": "999", "stars": 1},  # never asked: ignored
        {"dish_key": "XOI1", "chat_id": "111", "stars": 9},  # impossible: ignored
    ]}
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _Resp(payload))
    assert ratings.sync_ratings(conn, "https://w.test", "s") == 2
    assert ratings.rating_summary(conn) == {"XOI1": {"avg": 4.5, "count": 2}}
    payload["ratings"] = [{"dish_key": "XOI1", "chat_id": "111", "stars": 3}]  # re-rating overwrites
    assert ratings.sync_ratings(conn, "https://w.test", "s") == 1
    assert ratings.rating_summary(conn)["XOI1"] == {"avg": 3.5, "count": 2}
    text = json.dumps(build_payload(conn), ensure_ascii=False)
    assert build_payload(conn)["items"][0]["rating"] == {"avg": 3.5, "count": 2}
    assert "111" not in text and "222" not in text and "An" not in build_payload(conn)["items"][0]  # no chat ids


def test_comments_sync_hide_and_export_without_chat_ids(conn, monkeypatch):
    _dish(conn, "XOI1", name="Xôi xéo")
    _bought(conn, "111", "Nguyễn Văn An", "XOI1")
    _bought(conn, "222", "Bình", "XOI1")
    conn.executemany("INSERT INTO dish_rating_prompts VALUES ('XOI1', ?, '2026-12-01T00:00:00+00:00')", [("111",), ("222",)])
    payload = {
        "ratings": [{"dish_key": "XOI1", "chat_id": "111", "stars": 5}, {"dish_key": "XOI1", "chat_id": "222", "stars": 4}],
        "comments": [
            {"dish_key": "XOI1", "chat_id": "111", "text": "Rất ngon", "anon": False, "name": "An", "at": "2026-12-12T10:00:00+00:00"},
            {"dish_key": "XOI1", "chat_id": "222", "text": "Dẻo thơm", "anon": True, "name": "Cừu non vui tính", "at": "2026-12-12T11:00:00+00:00"},
            {"dish_key": "XOI1", "chat_id": "999", "text": "chưa mua", "anon": True, "name": "Mèo mướp ham ăn"},  # never asked
            {"dish_key": "XOI1", "chat_id": "111", "text": "   ", "anon": True, "name": "x"},  # empty
        ],
    }
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _Resp(payload))
    assert ratings.sync_ratings(conn, "https://w.test", "s") == 4  # 2 stars + 2 comments
    assert ratings.sync_ratings(conn, "https://w.test", "s") == 0  # nothing new

    # a comment arriving AFTER the star was already stored is still picked up
    _bought(conn, "333", "Chi", "XOI1")
    conn.execute("INSERT INTO dish_rating_prompts VALUES ('XOI1', '333', '2026-12-01T00:00:00+00:00')")
    payload["comments"] = [{"dish_key": "XOI1", "chat_id": "333", "text": "Ok", "anon": False, "name": "Chi"}]
    payload["ratings"] = []
    assert ratings.sync_ratings(conn, "https://w.test", "s") == 1

    shown = build_payload(conn)["items"][0]["comments"]
    assert [c["name"] for c in shown] == ["Chi", "Cừu non vui tính", "An"]  # newest first
    assert {"name": "An", "text": "Rất ngon", "date": "2026-12-12", "stars": 5} in shown
    text = json.dumps(build_payload(conn), ensure_ascii=False)
    for secret in ("111", "222", "333", "Nguyễn Văn An", "chat_id"):
        assert secret not in text

    ratings.set_comment_hidden(conn, "XOI1", "222", True)  # the owner's "Ẩn"
    assert [c["name"] for c in build_payload(conn)["items"][0]["comments"]] == ["Chi", "An"]
    payload["comments"] = [{"dish_key": "XOI1", "chat_id": "222", "text": "Dẻo thơm lắm", "anon": True, "name": "Cừu non vui tính"}]
    assert ratings.sync_ratings(conn, "https://w.test", "s") == 1  # edited text synced...
    assert [c["name"] for c in build_payload(conn)["items"][0]["comments"]] == ["Chi", "An"]  # ...but still hidden


def test_comments_are_wiped_by_reset(conn):
    from shop.core.reset import reset_transactional_data

    conn.execute("INSERT INTO dish_comments (dish_key, telegram_chat_id, comment, display_name, commented_at) VALUES ('X', '1', 'a', 'b', 'c')")
    reset_transactional_data(conn)
    assert conn.execute("SELECT COUNT(*) FROM dish_comments").fetchone()[0] == 0
