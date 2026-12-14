"""Tab "Việc cần làm" (29/11/2026): its own tab so reminders do not mix with
the money numbers on "Tổng quan"."""
import sqlite3
from collections.abc import Callable

from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shop.core.todo import todo_items

HEADERS = ["Việc cần làm", "Chi tiết"]


class TodoPage(QWidget):
    def __init__(self, conn: sqlite3.Connection, go_to: Callable[[str], None], parent=None):
        super().__init__(parent)
        self.conn = conn
        self._go_to = go_to
        self.items: list[dict] = []

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(self.open_selected)
        open_btn = QPushButton("Mở tab để làm")
        open_btn.clicked.connect(self.open_selected)
        row = QHBoxLayout()
        row.addWidget(open_btn)
        row.addStretch()

        layout = QVBoxLayout(self)
        layout.addWidget(self.hint)
        layout.addWidget(self.table)
        layout.addLayout(row)
        self.refresh()

    def refresh(self):
        self.items = todo_items(self.conn)
        self.hint.setText(
            ("Bấm đúp vào một dòng để mở tab làm việc đó. " if self.items else "Không còn việc nào đang chờ. ")
            + 'Đơn online tính đến lần "Đồng bộ ngay" gần nhất (tab Đơn hàng online).'
        )
        self.table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            for col, value in enumerate([item["task"], item["detail"]]):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self.table.resizeColumnToContents(0)

    def open_selected(self, *_):
        row = self.table.currentRow()
        if 0 <= row < len(self.items):
            self._go_to(self.items[row]["target"])
