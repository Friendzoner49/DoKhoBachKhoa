"""Section "🍜 Món đặt trước" (12/12/2026): everything about pre-order dishes in one place,
apart from the dry-goods tabs. Only the dashboard ("Tổng quan"), the to-do list, the customer
list (one customer, debt shown split into dry goods / dishes) and the settings are shared with the rest of the app."""
import sqlite3

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from shop.core.ratings import dish_keys, rating_summary, set_comment_hidden
from shop.ui.invoices_page import InvoicesPage
from shop.ui.online_orders_page import OnlineOrdersPage
from shop.ui.products_page import ProductsPage

RATING_HEADERS = ["Món", "Điểm trung bình", "Số lượt chấm", "Đã mời chấm", "Đang chờ gửi"]
COMMENT_HEADERS = ["Món", "Tên hiện trên web", "Ẩn danh", "Sao", "Nhận xét", "Ngày", "Khách (chỉ bạn thấy)", "Trên web"]


class RatingsPage(QWidget):
    """Read-only: how customers rated each dish (stars come in by themselves)."""

    def __init__(self, conn: sqlite3.Connection, parent=None):
        super().__init__(parent)
        self.conn = conn
        hint = QLabel(
            "Khách được mời chấm sao tự động sau khi bạn ghi nhận họ đã trả tiền hóa đơn món (30–60 phút sau, "
            "nhắc lại 1 lần sau 2 ngày). Điểm về app khi bấm \"Đồng bộ ngay\" ở tab Đơn món đặt."
        )
        hint.setWordWrap(True)
        self.table = QTableWidget(0, len(RATING_HEADERS))
        self.table.setHorizontalHeaderLabels(RATING_HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(False)
        comment_hint = QLabel(
            "Nhận xét của khách (khách tự chọn hiện tên hoặc ẩn danh). Nhận xét hiện trên website sau khi bạn bấm "
            "\"Cập nhật website giá\". Nhận xét không hợp, chọn dòng rồi bấm \"Ẩn / hiện lại\"."
        )
        comment_hint.setWordWrap(True)
        self.comment_table = QTableWidget(0, len(COMMENT_HEADERS))
        self.comment_table.setHorizontalHeaderLabels(COMMENT_HEADERS)
        self.comment_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.comment_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.comment_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.hide_button = QPushButton("Ẩn / hiện lại nhận xét đã chọn")
        self.hide_button.clicked.connect(self.toggle_hidden)
        self._comment_keys: list[tuple[str, str, bool]] = []
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.table, 1)
        layout.addWidget(comment_hint)
        layout.addWidget(self.comment_table, 2)
        buttons = QHBoxLayout()
        buttons.addWidget(self.hide_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.refresh()

    def toggle_hidden(self):
        row = self.comment_table.currentRow()
        if row < 0 or row >= len(self._comment_keys):
            return
        dish_key, chat_id, hidden = self._comment_keys[row]
        set_comment_hidden(self.conn, dish_key, chat_id, not hidden)
        self.refresh()
        self.comment_table.selectRow(row)

    def refresh(self):
        keys = {}
        for info in dish_keys(self.conn).values():
            keys[info["key"]] = info["name"]
        stars = rating_summary(self.conn)
        asked = dict(self.conn.execute("SELECT dish_key, COUNT(*) FROM dish_rating_prompts GROUP BY dish_key").fetchall())
        waiting = dict(
            self.conn.execute(
                "SELECT dish_key, COUNT(*) FROM dish_rating_queue WHERE pushed_at IS NULL GROUP BY dish_key"
            ).fetchall()
        )
        rows = sorted(keys.items(), key=lambda kv: (-(stars.get(kv[0], {}).get("count", 0)), kv[1].casefold()))
        self.table.setRowCount(len(rows))
        for row, (key, name) in enumerate(rows):
            s = stars.get(key)
            values = [
                name,
                f"★ {s['avg']:.1f}".replace(".", ",") if s else "—",
                str(s["count"]) if s else "0",
                str(asked.get(key, 0)),
                str(waiting.get(key, 0)),
            ]
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        self._refresh_comments(keys)

    def _refresh_comments(self, dish_names: dict[str, str]):
        rows = self.conn.execute(
            """
            SELECT c.dish_key, c.telegram_chat_id, c.display_name, c.anonymous, r.stars, c.comment,
                   substr(c.commented_at, 1, 10), cu.name, c.hidden
            FROM dish_comments c
            LEFT JOIN dish_ratings r ON r.dish_key = c.dish_key AND r.telegram_chat_id = c.telegram_chat_id
            LEFT JOIN telegram_customer_links l ON l.telegram_chat_id = c.telegram_chat_id
            LEFT JOIN customers cu ON cu.id = l.customer_id
            ORDER BY c.commented_at DESC
            """
        ).fetchall()
        self.comment_table.setRowCount(len(rows))
        self._comment_keys = []
        for row, (key, chat, shown, anon, stars, text, day, customer, hidden) in enumerate(rows):
            self._comment_keys.append((key, chat, bool(hidden)))
            values = [
                dish_names.get(key, key), shown, "Có" if anon else "Không", f"{stars} ★" if stars else "—",
                text, day or "", customer or "—", "Đã ẩn" if hidden else "Đang hiện",
            ]
            for col, value in enumerate(values):
                self.comment_table.setItem(row, col, QTableWidgetItem(value))
        self.comment_table.resizeColumnsToContents()


class DishesPage(QWidget):
    def __init__(self, conn: sqlite3.Connection, parent=None):
        super().__init__(parent)
        self.products_page = ProductsPage(conn, kind="dish")
        self.orders_page = OnlineOrdersPage(conn, kind="dish")
        self.invoices_page = InvoicesPage(conn, kind="dish")
        self.ratings_page = RatingsPage(conn)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.products_page, "Món ăn")
        self.tabs.addTab(self.orders_page, "Đơn món đặt")
        self.tabs.addTab(self.invoices_page, "Hóa đơn món")
        self.tabs.addTab(self.ratings_page, "Đánh giá sao")
        self.tabs.currentChanged.connect(lambda _i: self.refresh())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)

    def show_page(self, page: QWidget) -> None:
        self.tabs.setCurrentWidget(page)

    def refresh(self):
        widget = self.tabs.currentWidget()
        if hasattr(widget, "refresh"):
            widget.refresh()
