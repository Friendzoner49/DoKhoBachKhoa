"""A bot order mixing pre-order dishes and dry goods becomes two app orders
(29/11/2026); dishes take no part in supplier batches."""

from shop.core.arrival_notify import prepare_arrival_messages
from shop.core.online_orders import (
    _last_source_key,
    batch_demand_by_code,
    close_batch,
    list_online_orders,
    pending_demand_by_code,
    sync_from_bot,
)
from shop.core.products import set_sale_until, upsert_product
from shop.core.stock import order_cutoff_ms, sold_qty

from test_online_orders import _fake_urlopen

KEY = "sync:0000000005000-111-ab"


def _seed(conn):
    upsert_product(conn, "BUN01", "Bún khô", "goi", 150, source="test")
    upsert_product(conn, "BGOI03", "Bánh gối", "set", 84, source="test")
    set_sale_until(conn, "BGOI03", "2099-12-31")


def _order(*lines, key=KEY, total=None):
    return {
        "key": key,
        "telegram_chat_id": 111,
        "customer_label": "Khach",
        "total_estimated": total if total is not None else sum(q * p for _, q, p in lines),
        "created_at": "2026-11-29T10:00:00+00:00",
        "lines": [{"code": c, "qty": q, "name": c, "price": p} for c, q, p in lines],
    }


def _sync(conn, monkeypatch, *orders):
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen({"orders": list(orders)}))
    return sync_from_bot(conn, "https://example.test", "secret")


def _by_kind(conn):
    orders = list_online_orders(conn)
    assert len(orders) == 2
    return {o["preorder"]: o for o in orders}


def test_mixed_order_is_split_once_with_its_own_totals(conn, monkeypatch):
    _seed(conn)
    # 800 = 2x161 dry (bot total includes a 22 discount) + 1x500 dish
    mixed = _order(("BUN01", 2, 161), ("BGOI03", 1, 500), total=800)
    assert _sync(conn, monkeypatch, mixed) == 1
    assert _sync(conn, monkeypatch, mixed) == 0

    parts = _by_kind(conn)
    assert [l["code"] for l in parts[False]["lines"]] == ["BUN01"]
    assert [l["code"] for l in parts[True]["lines"]] == ["BGOI03"]
    assert (parts[False]["total_estimated"], parts[True]["total_estimated"]) == (300, 500)
    # the "#mon" suffix must not disturb the sync cursor or portion counting
    assert _last_source_key(conn) == "sync:0000000000000"
    assert order_cutoff_ms(conn, "1970-01-01T00:00:00+00:00") == 5000
    assert sold_qty(conn, "BGOI03", "2026-11-01T00:00:00+00:00") == 1


def test_single_kind_orders_are_not_split(conn, monkeypatch):
    _seed(conn)
    dry = _order(("BUN01", 1, 161), key="sync:0000000005000-111-aa")
    dish = _order(("BGOI03", 1, 500), ("BGOI03", 1, 500), key="sync:0000000006000-111-bb")
    _sync(conn, monkeypatch, dry, dish)
    assert len(list_online_orders(conn)) == 2
    keys = {r[0] for r in conn.execute("SELECT source_key FROM online_orders")}
    assert keys == {dry["key"], dish["key"]}


def test_batch_demand_and_arrival_messages_leave_dishes_out(conn, monkeypatch):
    _seed(conn)
    _sync(conn, monkeypatch, _order(("BUN01", 2, 161), ("BGOI03", 1, 500)))
    assert [d["code"] for d in pending_demand_by_code(conn)] == ["BUN01"]

    batch_id = close_batch(conn)
    parts = _by_kind(conn)
    assert (parts[False]["batch_id"], parts[True]["batch_id"]) == (batch_id, None)

    # a dish order batched by an older version of the app is ignored too
    conn.execute("UPDATE online_orders SET batch_id = ?", (batch_id,))
    assert [d["code"] for d in batch_demand_by_code(conn, batch_id)] == ["BUN01"]
    assert [m["online_order_id"] for m in prepare_arrival_messages(conn, batch_id)] == [parts[False]["id"]]
