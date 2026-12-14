"""Báo riêng cho khách đã từng mua món khi mở bán lại (13/12/2026)."""
import json

from shop.core import stock
from shop.core.dish_notify import build_dish_message, notify_past_buyers, past_buyer_chats
from shop.core.online_orders import list_online_orders, sync_from_bot
from shop.core.products import get_product, set_fixed_price, set_sale_until, upsert_product

from test_online_orders import _fake_urlopen as _orders_urlopen, _sample_order


def _dish(conn):
    upsert_product(conn, "XOI", "Xôi xéo", "xuất", 0, source="test")
    set_sale_until(conn, "XOI", "2099-12-31")
    set_fixed_price(conn, "XOI", 300)
    stock.set_stock_limit(conn, "XOI", 8)


def _buy(conn, monkeypatch, chat, key, code="XOI"):
    order = _sample_order(f"sync:{key}-{chat}-abcd", chat_id=chat, code=code, qty=1, name="Xôi xéo", price=300)
    order["created_at"] = "2020-01-01T10:00:00.000Z"
    monkeypatch.setattr("urllib.request.urlopen", _orders_urlopen({"orders": [order]}))
    sync_from_bot(conn, "https://bot.example", "s")


def test_only_past_buyers_of_this_dish_are_chosen_and_text_has_slots_and_deadline(conn, monkeypatch):
    _dish(conn)
    upsert_product(conn, "KHAC", "Món khác", "x", 10, source="test")
    _buy(conn, monkeypatch, 111, "4000000000001")
    _buy(conn, monkeypatch, 222, "4000000000002", code="KHAC")
    assert past_buyer_chats(conn, ["XOI"]) == ["111"]
    set_sale_until(conn, "XOI", "2099-12-31", "20:00")
    text = build_dish_message(conn, get_product(conn, "XOI"))
    assert "Xôi xéo" in text and "300" in text and "20:00 ngày 31/12/2099" in text
    assert "còn" in text and "suất" in text
    assert "222" not in text and "111" not in text


def test_notify_sends_one_message_per_chat_and_counts_failures(conn, monkeypatch):
    _dish(conn)
    sent_bodies = []

    class R:
        def __init__(self, d): self.d = json.dumps(d).encode()
        def read(self): return self.d
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout=None):
        body = json.loads(req.data.decode())
        sent_bodies.append((req.full_url, body))
        return R({"results": [{"chat_id": m["chat_id"], "ok": m["chat_id"] != "2"} for m in body["messages"]]})

    monkeypatch.setattr("urllib.request.urlopen", fake)
    assert notify_past_buyers(conn, get_product(conn, "XOI"), "https://bot.example", "s", chats=["1", "2"]) == (1, 1)
    url, body = sent_bodies[0]
    assert url.endswith("/notify/arrival") and [m["chat_id"] for m in body["messages"]] == ["1", "2"]
