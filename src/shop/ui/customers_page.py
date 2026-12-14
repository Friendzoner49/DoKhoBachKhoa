import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shop.core.customers import add_customer, delete_customer, get_customer, list_customers, update_customer
from shop.core.online_orders import known_telegram_chats, link_customer, unlink_customer
from shop.core.payments import add_payment
from shop.core.ratings import auto_step
from shop.paths import bot_sync_settings
from shop.core.summary import (
    PAID,
    UNPAID,
    all_customers_debt,
    customer_debt,
    customer_debt_split,
    customer_ledger,
    invoice_remaining,
    unpaid_invoices,
)
from shop.core.text import normalize
from shop.ui.dialogs import CustomerDialog, PaymentDialog, PaymentsListDialog
from shop.ui.invoice_editor import InvoiceEditorDialog

HEADERS = ["Tên khách hàng", "Công nợ hiện tại (RUB)", "Nợ đồ khô", "Nợ món đặt", "Địa chỉ", "Liên hệ", "% markup", "Hoạt động"]
DEBT_COL = 1
LEDGER_HEADERS = ["Ngày", "Loại", "Mặt hàng / ghi chú", "Số tiền (RUB)", "Thanh toán"]
LEDGER_TEXT_COL = 2
LEDGER_AMOUNT_COL = 3
LEDGER_STATUS_COL = 4
_KIND_LABELS = {"opening": "Nợ đầu kỳ", "online": "Đơn online #{}"}
_NOT_COUNTED = {"draft", "cancelled", "online"}
NO_CUSTOMER_TEXT = "Bấm vào một khách ở bảng trên để xem các đơn và công nợ của khách đó."


def _money(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class _SortItem(QTableWidgetItem):
    """A cell that sorts by its key (a number, a date, accent-free text), not by
    the text shown: "1.200" must come after "950"."""

    def __init__(self, text: str, key):
        super().__init__(text)
        self.key = key

    def __lt__(self, other):
        return self.key < other.key


def _sortable(table: QTableWidget):
    """Click any column title to sort by it, click again to reverse."""
    table.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)  # until then: our own order
    table.setSortingEnabled(True)


def _status_color(status: str) -> str:
    if status == PAID:
        return "#1b7f3b"
    return "#c0392b" if status == UNPAID else "#b36b00"


class CustomersPage(QWidget):
    def __init__(self, conn: sqlite3.Connection, parent=None):
        super().__init__(parent)
        self.conn = conn

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        # first click on the debt title: biggest debt first
        self.table.horizontalHeaderItem(DEBT_COL).setData(Qt.ItemDataRole.InitialSortOrderRole, Qt.SortOrder.DescendingOrder)
        _sortable(self.table)

        add_btn = QPushButton("Thêm khách hàng")
        add_btn.clicked.connect(self.add_customer_dialog)
        edit_btn = QPushButton("Sửa")
        edit_btn.clicked.connect(self.edit_customer_dialog)
        toggle_btn = QPushButton("Ngừng/Mở hoạt động")
        toggle_btn.clicked.connect(self.toggle_active)
        delete_btn = QPushButton("🗑 Xóa khách hàng")
        delete_btn.clicked.connect(self.delete_customer_dialog)
        link_btn = QPushButton("🔗 Liên kết Telegram…")
        link_btn.clicked.connect(self.link_telegram_dialog)
        payment_btn = QPushButton("Ghi nhận thanh toán")
        payment_btn.clicked.connect(self.record_payment)
        history_btn = QPushButton("Lịch sử thanh toán")
        history_btn.clicked.connect(self.show_payment_history)

        buttons = QHBoxLayout()
        buttons.addWidget(add_btn)
        buttons.addWidget(edit_btn)
        buttons.addWidget(toggle_btn)
        buttons.addWidget(delete_btn)
        buttons.addWidget(link_btn)
        buttons.addStretch()
        buttons.addWidget(payment_btn)
        buttons.addWidget(history_btn)

        self.ledger_label = QLabel(NO_CUSTOMER_TEXT)
        self.ledger_label.setWordWrap(True)
        # the corner figures: what to look at first
        self.total_label = QLabel()
        self.total_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        self.total_label.setTextFormat(Qt.TextFormat.RichText)
        self.customer_total_label = QLabel()
        self.customer_total_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.customer_total_label.setTextFormat(Qt.TextFormat.RichText)
        self.ledger_table = QTableWidget(0, len(LEDGER_HEADERS))
        self.ledger_table.setHorizontalHeaderLabels(LEDGER_HEADERS)
        self.ledger_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.ledger_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.ledger_table.verticalHeader().setVisible(False)
        self.ledger_table.cellDoubleClicked.connect(self.open_ledger_row)
        _sortable(self.ledger_table)
        self._ledger_rows: list[dict] = []

        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_head = QHBoxLayout()
        detail_head.addWidget(self.ledger_label, 1)
        detail_head.addWidget(self.customer_total_label)
        detail_layout.addLayout(detail_head)
        detail_layout.addWidget(self.ledger_table)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.table)
        splitter.addWidget(detail)
        splitter.setSizes([320, 360])
        splitter.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.total_label)
        layout.addWidget(splitter)

        self.table.itemSelectionChanged.connect(self.show_ledger)
        self.refresh()

    def refresh(self):
        keep = self._selected_id()
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.table.setSortingEnabled(False)  # or rows move while being filled
        customers = list_customers(self.conn, active_only=False)
        self.table.setRowCount(len(customers))
        for row, c in enumerate(customers):
            debt = customer_debt(self.conn, c["id"])
            split = customer_debt_split(self.conn, c["id"])
            values = [
                c["name"],
                _money(debt),
                _money(split["grocery"]),
                _money(split["dish"]),
                c["address"] or "",
                c["contact"] or "",
                f"{c['default_markup_pct']:g}",
                ("Có" if c["active"] else "Không") + (" · dùng nội bộ" if c["internal"] else ""),
            ]
            keys = [normalize(c["name"]), debt, split["grocery"], split["dish"], normalize(values[4]), normalize(values[5]),
                    c["default_markup_pct"], normalize(values[7])]
            for col, value in enumerate(values):
                item = _SortItem(value, keys[col])
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, c["id"])
                if col in (DEBT_COL, DEBT_COL + 1, DEBT_COL + 2):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    part = (debt, split["grocery"], split["dish"])[col - DEBT_COL]
                    if part > 0:
                        item.setForeground(QColor(_status_color(UNPAID)))
                        font = item.font()
                        font.setBold(True)
                        item.setFont(font)
                self.table.setItem(row, col, item)
        self.table.setSortingEnabled(True)  # re-sorts by the column last clicked
        self.table.resizeColumnsToContents()
        for row in range(self.table.rowCount()):  # a rename or a sort can move the row
            if self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == keep:
                self.table.selectRow(row)
        self.table.blockSignals(False)
        self._show_totals()
        self.show_ledger()

    def _show_totals(self):
        debts = [c["debt"] for c in all_customers_debt(self.conn)]
        owing = [d for d in debts if d > 0]
        prepaid = -sum(d for d in debts if d < 0)
        text = (
            f'Tổng khách đang nợ: <span style="font-size:20pt; font-weight:bold; color:{_status_color(UNPAID)}">'
            f"{_money(sum(owing))} ₽</span><br>{len(owing)} khách còn nợ · "
            f"{len(invoice_remaining(self.conn))} hóa đơn chưa trả đủ"
        )
        if prepaid:
            text += f" · khách trả dư {_money(prepaid)} ₽"
        self.total_label.setText(text)

    def show_ledger(self):
        customer_id = self._selected_id()
        if customer_id is None:
            self._ledger_rows = []
            self.ledger_table.setRowCount(0)
            self.ledger_label.setText(NO_CUSTOMER_TEXT)
            self.customer_total_label.clear()
            return
        name = get_customer(self.conn, customer_id)["name"]
        ledger = customer_ledger(self.conn, customer_id)
        if ledger["internal"]:
            summary = f"{name}: khách dùng nội bộ, không tính công nợ."
            self.customer_total_label.clear()
        else:
            summary = (
                f"{name}: nợ đầu kỳ {_money(ledger['opening'])} "
                f"+ hóa đơn {_money(ledger['invoiced'])} − đã trả {_money(ledger['paid'])}."
            )
            debt = ledger["debt"]
            title, color = ("Còn nợ", UNPAID) if debt > 0 else ("Khách trả dư" if debt < 0 else "Còn nợ", PAID)
            self.customer_total_label.setText(
                f'{title}: <span style="font-size:18pt; font-weight:bold; color:{_status_color(color)}">'
                f"{_money(abs(debt))} ₽</span>"
            )
        # payments are not listed: the "Thanh toán" column and "đã trả" say it,
        # and "Lịch sử thanh toán" has each one
        rows = [e for e in ledger["rows"] if e["kind"] != "payment"]
        if not rows:
            summary += " Chưa có đơn nào."
        else:
            summary += " Bấm đúp vào một hóa đơn để mở."
        self.ledger_label.setText(summary)

        self._ledger_rows = rows
        self.ledger_table.setSortingEnabled(False)
        # a sort clicked for the previous customer must not scramble this one's timeline
        self.ledger_table.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.ledger_table.setRowCount(len(self._ledger_rows))
        for row, e in enumerate(self._ledger_rows):
            day = "/".join(reversed(e["date"].split("-")))
            kind = _KIND_LABELS.get(e["kind"], "Hóa đơn #{}").format(e["id"])
            amount = _money(e["amount"])
            keys = [e["date"], normalize(kind), normalize(e["text"]), e["amount"] or 0, e["status"]]
            for col, value in enumerate([day, kind, e["text"], amount, e["status"]]):
                item = _SortItem(value, keys[col])
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, row)  # index in _ledger_rows, survives sorting
                if col == LEDGER_AMOUNT_COL:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if col == LEDGER_TEXT_COL:
                    item.setToolTip(value.replace(", ", "\n"))
                if e["kind"] in _NOT_COUNTED:
                    item.setForeground(QColor("gray"))
                elif col == LEDGER_STATUS_COL and value:
                    item.setForeground(QColor(_status_color(value)))
                self.ledger_table.setItem(row, col, item)
        self.ledger_table.setSortingEnabled(True)
        self.ledger_table.resizeColumnsToContents()
        self.ledger_table.setColumnWidth(LEDGER_TEXT_COL, min(self.ledger_table.columnWidth(LEDGER_TEXT_COL), 420))

    def open_ledger_row(self, row: int, _column: int = 0):
        cell = self.ledger_table.item(row, 0)
        if cell is None:
            return
        entry = self._ledger_rows[cell.data(Qt.ItemDataRole.UserRole)]
        if entry["kind"] not in ("invoice", "draft", "cancelled"):
            return
        InvoiceEditorDialog(self, self.conn, entry["id"]).exec()
        self.refresh()

    def _selected_id(self) -> int | None:
        row = self.table.currentRow()
        cell = self.table.item(row, 0) if row >= 0 else None
        return None if cell is None else cell.data(Qt.ItemDataRole.UserRole)

    def add_customer_dialog(self):
        dialog = CustomerDialog(self)
        if dialog.exec():
            values = dialog.values()
            if not values["name"]:
                QMessageBox.warning(self, "Thiếu thông tin", "Cần nhập tên khách hàng.")
                return
            add_customer(self.conn, **values)
            self.refresh()

    def edit_customer_dialog(self):
        customer_id = self._selected_id()
        if customer_id is None:
            return
        customer = get_customer(self.conn, customer_id)
        dialog = CustomerDialog(self, customer=customer)
        if dialog.exec():
            update_customer(self.conn, customer_id, **dialog.values())
            self.refresh()

    def toggle_active(self):
        customer_id = self._selected_id()
        if customer_id is None:
            return
        customer = get_customer(self.conn, customer_id)
        update_customer(self.conn, customer_id, active=int(not customer["active"]))
        self.refresh()

    def delete_customer_dialog(self):
        customer_id = self._selected_id()
        if customer_id is None:
            return
        customer = get_customer(self.conn, customer_id)
        confirm = QMessageBox.question(
            self,
            "Xóa khách hàng",
            f'Xóa hẳn khách hàng "{customer["name"]}"? Không thể hoàn tác.',
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_customer(self.conn, customer_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Không thể xóa", str(exc))
            return
        self.refresh()

    def link_telegram_dialog(self):
        customer_id = self._selected_id()
        if customer_id is None:
            QMessageBox.information(self, "Chọn khách hàng", "Hãy chọn một khách hàng trước.")
            return
        customer = get_customer(self.conn, customer_id)
        chats = known_telegram_chats(self.conn)
        if not chats:
            QMessageBox.information(
                self, "Chưa có chat nào",
                'Chưa có khách nào đặt đơn qua bot. Bấm "Đồng bộ từ Telegram" ở tab Đơn hàng online trước.',
            )
            return
        names = {c["id"]: c["name"] for c in list_customers(self.conn, active_only=False)}
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Liên kết Telegram — {customer['name']}")
        dialog.resize(520, 420)
        hint = QLabel(
            f'Tích các chat Telegram thuộc về "{customer["name"]}". Chat đang gắn với khách khác sẽ được chuyển sang '
            "khách này. Hóa đơn gửi qua Telegram chỉ đến đúng các chat được tích."
        )
        hint.setWordWrap(True)
        listing = QListWidget()
        for chat in chats:
            owner = chat["customer_id"]
            suffix = "" if owner is None else (" — đang gắn: " + names.get(owner, f"#{owner}") if owner != customer_id else "")
            item = QListWidgetItem(f"{chat['label']} · id {chat['chat_id']}{suffix}")
            item.setData(Qt.ItemDataRole.UserRole, chat["chat_id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if owner == customer_id else Qt.CheckState.Unchecked)
            listing.addItem(item)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(hint)
        layout.addWidget(listing)
        layout.addWidget(buttons)
        if not dialog.exec():
            return
        for i in range(listing.count()):
            item = listing.item(i)
            chat_id = item.data(Qt.ItemDataRole.UserRole)
            was_mine = next(c for c in chats if c["chat_id"] == chat_id)["customer_id"] == customer_id
            checked = item.checkState() == Qt.CheckState.Checked
            if checked:
                link_customer(self.conn, chat_id, customer_id)
            elif was_mine:
                unlink_customer(self.conn, chat_id)
        self.refresh()

    def record_payment(self):
        customer_id = self._selected_id()
        if customer_id is None:
            QMessageBox.information(self, "Chọn khách hàng", "Hãy chọn một khách hàng trước.")
            return
        dialog = PaymentDialog(
            self, unpaid=unpaid_invoices(self.conn, customer_id), debt=max(customer_debt(self.conn, customer_id), 0)
        )
        if dialog.exec():
            add_payment(self.conn, customer_id, **dialog.values())
            # Dish invoices that are now paid: the bot will ask the customer for stars in 30-60 min.
            auto_step(self.conn, *bot_sync_settings())
            self.refresh()

    def show_payment_history(self):
        customer_id = self._selected_id()
        if customer_id is None:
            QMessageBox.information(self, "Chọn khách hàng", "Hãy chọn một khách hàng trước.")
            return
        customer = get_customer(self.conn, customer_id)
        dialog = PaymentsListDialog(self, self.conn, customer_id, customer["name"])
        dialog.exec()
        self.refresh()  # a deleted payment changes the debt column
