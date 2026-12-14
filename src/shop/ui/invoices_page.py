import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shop.core.customers import get_customer, list_customers
from shop.core.invoice_send import InvoiceSendError, build_invoice_message, send_invoice_to_customer
from shop.core.invoices import DISH_GROUP, create_invoice, get_invoice, invoice_groups, set_delivered
from shop.core.summary import invoice_remaining, payment_label
from shop.paths import bot_sync_settings
from shop.ui.invoice_editor import InvoiceEditorDialog

HEADERS = ["Đợt / số hóa đơn", "Khách hàng", "Ngày", "Trạng thái", "Tổng tiền (RUB)", "Thanh toán", "Giao hàng", "Đã gửi Telegram"]
TOTAL_COL = 4
STATUS_LABELS = {"draft": "Nháp", "finalized": "Đã hoàn tất", "cancelled": "Đã hủy"}
ID_ROLE = Qt.ItemDataRole.UserRole  # invoice id; None on a group header
GROUP_ROLE = Qt.ItemDataRole.UserRole + 1
DELIVERY_COL = 6
DELIVERED_BG = "#d9f2dc"  # hex strings: Qt colour objects at import time outlive QApplication
PENDING_BG = "#ffe3b8"


def _money(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _group_title(key, closed_at: str | None) -> str:
    if key == DISH_GROUP:
        return "Món đặt trước"
    if key is None:
        return "Chưa thuộc đợt nào"
    day = "/".join(reversed(closed_at[:10].split("-")))
    return f"Đợt #{key} (chốt {day})"


class InvoicesPage(QWidget):
    def __init__(self, conn: sqlite3.Connection, parent=None, kind: str = "all"):
        """kind: "dish" = only the pre-order dish invoices, "grocery" = every other invoice,
        "all" = both (tests / old layout)."""
        super().__init__(parent)
        self.conn = conn
        self.kind = kind

        self.customer_combo = QComboBox()
        new_btn = QPushButton("Tạo hóa đơn mới")
        new_btn.clicked.connect(self.new_invoice)
        open_btn = QPushButton("Mở hóa đơn")
        open_btn.clicked.connect(self.open_selected)

        top = QHBoxLayout()
        top.addWidget(self.customer_combo, 1)
        top.addWidget(new_btn)
        top.addWidget(open_btn)
        send_btn = QPushButton("📨 Gửi hóa đơn cho khách (Telegram)")
        send_btn.setToolTip(
            "Gửi bản tóm tắt bằng chữ của hóa đơn đang chọn cho khách đó qua Telegram.\n"
            "Chỉ gửi được hóa đơn đã hoàn tất, và khách phải đã liên kết Telegram."
        )
        send_btn.clicked.connect(self.send_selected)
        top.addWidget(send_btn)
        copy_btn = QPushButton("📋 Copy nội dung hóa đơn")
        copy_btn.setToolTip(
            "Chép bản tóm tắt hóa đơn đang chọn để tự dán vào Zalo/Telegram cho khách chưa liên kết bot."
        )
        copy_btn.clicked.connect(self.copy_selected)
        top.addWidget(copy_btn)

        deliver_btn = QPushButton("✅ Đã giao")
        deliver_btn.setToolTip(
            "Đánh dấu đã giao hàng cho các hóa đơn đang chọn (Ctrl/Shift để chọn nhiều).\n"
            "Bấm vào tên một đợt để đánh dấu cả đợt đó."
        )
        deliver_btn.clicked.connect(self._on_deliver_clicked)
        undeliver_btn = QPushButton("↩ Chưa giao")
        undeliver_btn.setToolTip("Bỏ dấu 'đã giao' của các hóa đơn đang chọn (bấm nhầm).")
        undeliver_btn.clicked.connect(self._on_undeliver_clicked)
        self.pending_only = QCheckBox("Chỉ hiện đơn chưa giao")
        self.pending_only.toggled.connect(self._on_pending_toggled)
        delivery_bar = QHBoxLayout()
        delivery_bar.addWidget(deliver_btn)
        delivery_bar.addWidget(undeliver_btn)
        delivery_bar.addWidget(self.pending_only)
        delivery_bar.addStretch()

        # one collapsible group per batch; double-click on a group opens/closes it
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(HEADERS)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # The list only, 15% bigger than the 9pt (12px) lists draw with: rows were easy
        # to mis-click. A stylesheet, because setFont() is undone when Qt re-polishes.
        self.tree.setStyleSheet("QTreeWidget { font-size: 14px; }")
        self.tree.itemDoubleClicked.connect(self.open_selected)
        self.tree.itemExpanded.connect(self._fit_columns)  # closed rows don't count for width

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(delivery_bar)
        layout.addWidget(self.tree)

        self.refresh()

    def refresh(self):
        self._customers = list_customers(self.conn, active_only=True)
        self.customer_combo.clear()
        for c in self._customers:
            self.customer_combo.addItem(c["name"], c["id"])

        self._fill_tree()

    def _fill_tree(self, show_id: int | None = None):
        """Rebuild, keeping what the owner had open and selected."""
        opened = set()
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            if group.isExpanded():
                opened.add(group.data(0, GROUP_ROLE))
        if show_id is None:
            show_id = self._selected_id()

        self.tree.clear()
        customers_by_id = {c["id"]: c["name"] for c in list_customers(self.conn, active_only=False)}
        internal = {c["id"] for c in list_customers(self.conn, active_only=False) if c["internal"]}
        remaining = invoice_remaining(self.conn)
        sent = {r[0] for r in self.conn.execute("SELECT id FROM invoices WHERE telegram_sent_at IS NOT NULL")}
        delivered_ids = {r[0] for r in self.conn.execute("SELECT id FROM invoices WHERE delivered_at IS NOT NULL")}
        pending_only = self.pending_only.isChecked()
        selected = None
        for key, closed_at, invoices in invoice_groups(self.conn):
            if self.kind != "all" and (key == DISH_GROUP) != (self.kind == "dish"):
                continue
            group = QTreeWidgetItem(self.tree)
            group.setData(0, GROUP_ROLE, str(key))
            total = owed = drafts = to_deliver = done = shown = 0
            for inv in invoices:
                needs_delivery = inv["status"] == "finalized" and inv["customer_id"] not in internal
                if pending_only and (not needs_delivery or inv["id"] in delivered_ids):
                    continue
                shown += 1
                amount = get_invoice(self.conn, inv["id"])["total"]
                payment = ""
                if inv["status"] == "finalized":
                    total += amount
                    owed += remaining.get(inv["id"], 0)
                    if inv["customer_id"] not in internal:
                        payment = payment_label(amount, remaining.get(inv["id"], 0))
                drafts += inv["status"] == "draft"
                delivery = ""
                if needs_delivery:
                    to_deliver += 1
                    if inv["id"] in delivered_ids:
                        done += 1
                        delivery = "✅ Đã giao"
                    else:
                        delivery = "⏳ Chưa giao"
                item = QTreeWidgetItem(group, [
                    f"#{inv['id']}",
                    customers_by_id.get(inv["customer_id"], "?"),
                    inv["invoice_date"],
                    STATUS_LABELS.get(inv["status"], inv["status"]),
                    _money(amount),
                    payment,
                    delivery,
                    "Có" if inv["id"] in sent else "",
                ])
                item.setData(0, ID_ROLE, inv["id"])
                if delivery:
                    item.setBackground(DELIVERY_COL, QBrush(QColor(DELIVERED_BG if inv["id"] in delivered_ids else PENDING_BG)))
                item.setTextAlignment(TOTAL_COL, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if inv["id"] == show_id:
                    selected = item
            if pending_only and shown == 0:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(group))
                continue
            group.setText(0, f"{_group_title(key, closed_at)} — {len(invoices)} hóa đơn")
            if to_deliver:
                group.setText(DELIVERY_COL, f"Đã giao {done}/{to_deliver}" if done < to_deliver else f"✅ Giao đủ {to_deliver}/{to_deliver}")
                group.setBackground(DELIVERY_COL, QBrush(QColor(DELIVERED_BG if done == to_deliver else PENDING_BG)))
            group.setFirstColumnSpanned(False)
            group.setText(3, f"{drafts} nháp" if drafts else "")
            group.setText(TOTAL_COL, _money(total))
            group.setTextAlignment(TOTAL_COL, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            group.setText(5, f"Còn thu {_money(owed)} ₽" if owed else "")
            font = group.font(0)
            font.setBold(True)
            for col in range(len(HEADERS)):
                group.setFont(col, font)
            group.setExpanded(str(key) in opened)
        if selected is not None:
            self.tree.setCurrentItem(selected)  # also opens its group
        self._fit_columns()

    def _fit_columns(self, *_):
        for col in range(len(HEADERS)):
            self.tree.resizeColumnToContents(col)

    def _selected_id(self) -> int | None:
        item = self.tree.currentItem()
        return None if item is None else item.data(0, ID_ROLE)

    def _delivery_target_ids(self) -> list[int]:
        """Invoices under the selection: a picked invoice, or every invoice of a picked batch."""
        ids: list[int] = []
        for item in self.tree.selectedItems():
            if item.parent() is None:
                ids += [item.child(i).data(0, ID_ROLE) for i in range(item.childCount())]
            else:
                ids.append(item.data(0, ID_ROLE))
        return list(dict.fromkeys(ids))

    # Bound methods, not lambdas: a lambda holding self makes a reference cycle that is only
    # collected at interpreter exit, when Qt is already gone (crashed the test process on exit).
    def _on_deliver_clicked(self, *_):
        self.mark_delivered(True)

    def _on_undeliver_clicked(self, *_):
        self.mark_delivered(False)

    def _on_pending_toggled(self, *_):
        self._fill_tree()

    def mark_delivered(self, delivered: bool):
        ids = self._delivery_target_ids()
        if not ids:
            QMessageBox.information(
                self, "Chưa chọn hóa đơn", "Bấm chọn hóa đơn (hoặc tên cả một đợt) trước, rồi bấm lại."
            )
            return
        internal = {c["id"] for c in list_customers(self.conn, active_only=False) if c["internal"]}
        ids = [i for i in ids if get_invoice(self.conn, i)["customer_id"] not in internal]
        set_delivered(self.conn, ids, delivered)
        self._fill_tree()

    def new_invoice(self):
        if self.customer_combo.count() == 0:
            QMessageBox.information(self, "Chưa có khách hàng", "Hãy thêm khách hàng trước ở tab Khách hàng.")
            return
        customer_id = self.customer_combo.currentData()
        invoice_id = create_invoice(self.conn, customer_id)
        self.refresh()
        self._fill_tree(show_id=invoice_id)
        self._open_editor(invoice_id)

    def open_selected(self, *_):
        invoice_id = self._selected_id()
        if invoice_id is not None:
            self._open_editor(invoice_id)

    def copy_selected(self):
        invoice_id = self._selected_id()
        if invoice_id is None:
            QMessageBox.information(self, "Chưa chọn hóa đơn", "Bấm vào một đợt để mở ra, rồi chọn 1 hóa đơn.")
            return
        QApplication.clipboard().setText(build_invoice_message(self.conn, invoice_id))
        QMessageBox.information(self, "Đã copy", "Đã copy nội dung hóa đơn — dán (Ctrl+V) vào tin nhắn cho khách.")

    def send_selected(self):
        invoice_id = self._selected_id()
        if invoice_id is None:
            QMessageBox.information(self, "Chưa chọn hóa đơn", "Bấm vào một đợt để mở ra, rồi chọn 1 hóa đơn.")
            return
        invoice = get_invoice(self.conn, invoice_id)
        customer = get_customer(self.conn, invoice["customer_id"])
        already = self.conn.execute("SELECT telegram_sent_at FROM invoices WHERE id = ?", (invoice_id,)).fetchone()[0]
        text = (
            f"Gửi hóa đơn #{invoice_id} ({invoice['total']:,} ₽) cho khách \"{customer['name']}\" qua Telegram?\n"
            "Tin nhắn KHÔNG thể thu hồi sau khi gửi."
        ).replace(",", ".")
        if already:
            text += "\n\n⚠ Hóa đơn này ĐÃ gửi trước đó — gửi nữa khách sẽ nhận 2 tin."
        if QMessageBox.question(self, "Gửi hóa đơn?", text) != QMessageBox.StandardButton.Yes:
            return
        worker_url, sync_secret = bot_sync_settings()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            sent = send_invoice_to_customer(self.conn, invoice_id, worker_url, sync_secret)
        except InvoiceSendError as e:
            QMessageBox.warning(self, "Không gửi được", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.information(self, "Đã gửi", f"Đã gửi hóa đơn cho khách \"{customer['name']}\" ({sent} cuộc trò chuyện).")
        self.refresh()

    def _open_editor(self, invoice_id: int):
        dialog = InvoiceEditorDialog(self, self.conn, invoice_id)
        dialog.exec()
        self.refresh()
