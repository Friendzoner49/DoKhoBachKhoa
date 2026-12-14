"""Nút đăng "hàng đã về" lên kênh nằm ở tab Đơn hàng online (không còn trong BatchReviewDialog).
Không gửi thật: post_channel_text bị thay bằng hàm ghi lại."""
import inspect

from PySide6.QtWidgets import QMessageBox, QPushButton

from shop.ui import online_orders_page as oop
from shop.ui import supplier_invoices_page as sip


def _channel_buttons(widget):
    return [b for b in widget.findChildren(QPushButton) if "hàng đã về" in b.text()]


def _quiet(monkeypatch, answer=QMessageBox.StandardButton.Yes):
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: answer))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(oop, "bot_sync_settings", lambda: ("https://example.test", "secret"))


def _capture_posts(monkeypatch):
    sent = []
    monkeypatch.setattr(oop, "post_channel_text", lambda url, secret, text, *a, **k: sent.append((url, secret, text)))
    return sent


def test_online_orders_page_has_the_channel_button(qapp, conn):
    assert len(_channel_buttons(oop.OnlineOrdersPage(conn))) == 1


def test_dish_tab_and_supplier_tab_have_no_channel_button(qapp, conn):
    dish_page = oop.OnlineOrdersPage(conn, kind="dish")
    assert not any(b.isVisibleTo(dish_page) for b in _channel_buttons(dish_page))
    assert _channel_buttons(sip.SupplierInvoicesPage(conn)) == []


def test_batch_review_dialog_no_longer_posts_to_the_channel():
    source = inspect.getsource(oop.BatchReviewDialog)
    assert "post_channel_text" not in source
    assert "📢" not in source


def test_button_posts_the_edited_text(qapp, conn, monkeypatch):
    _quiet(monkeypatch)
    sent = _capture_posts(monkeypatch)
    drafts = []

    def fake_ask(parent, default_text):
        drafts.append(default_text)
        return "  Đơn giữa tháng đã về!!!  ", True

    monkeypatch.setattr(oop, "_ask_channel_post", fake_ask)
    page = oop.OnlineOrdersPage(conn)

    _channel_buttons(page)[0].click()

    assert drafts and drafts[0].strip()  # có bài soạn sẵn
    assert sent == [("https://example.test", "secret", "Đơn giữa tháng đã về!!!")]


def test_closing_the_draft_posts_nothing(qapp, conn, monkeypatch):
    _quiet(monkeypatch)
    sent = _capture_posts(monkeypatch)
    monkeypatch.setattr(oop, "_ask_channel_post", lambda parent, default_text: ("Bài bất kỳ", False))

    oop.OnlineOrdersPage(conn).post_to_channel()

    assert sent == []


def test_answering_no_posts_nothing(qapp, conn, monkeypatch):
    _quiet(monkeypatch, answer=QMessageBox.StandardButton.No)
    sent = _capture_posts(monkeypatch)
    monkeypatch.setattr(oop, "_ask_channel_post", lambda parent, default_text: ("Bài bất kỳ", True))

    oop.OnlineOrdersPage(conn).post_to_channel()

    assert sent == []
