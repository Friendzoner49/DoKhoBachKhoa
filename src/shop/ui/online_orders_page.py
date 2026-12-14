import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from datetime import date

from shop.core.channel_announce import (
    AnnounceError,
    build_arrival_post,
    default_batch_name,
    default_deadline,
    post_channel_text,
)
from shop.core.arrival_notify import (
    NotifyError,
    prepare_pickup_reminders,
    send_arrival_notifications,
    send_pickup_reminders,
)
from shop.core.customers import list_customers
from shop.core.ratings import auto_step
from shop.core.online_orders import (
    SyncError,
    batch_delivered_by_code,
    batch_demand_by_code,
    batch_excluded_codes,
    batch_linked_invoices,
    batch_shortage_report,
    close_batch,
    convert_to_invoice,
    demand_order_text,
    demand_order_tsv,
    link_invoice_to_batch,
    linked_customer_id,
    list_batch_order_lines_for_code,
    list_batches,
    list_online_orders,
    mark_cancelled,
    order_batch_label,
    pending_demand_by_code,
    set_code_excluded,
    set_order_line_excluded,
    set_order_line_qty,
    supplier_order_lines,
    sync_from_bot,
    undo_batch,
    unlink_invoice_from_batch,
)
from shop.core.supplier_invoices import list_invoices
from shop.paths import bot_sync_settings, set_bot_sync_settings
from shop.ui.dialogs import BotSyncSettingsDialog, CustomerPickerDialog
from shop.ui.customers_page import _SortItem, _sortable
from shop.ui.invoice_editor import InvoiceEditorDialog

ITEMS_COL = 4  # cột "Mặt hàng" trong HEADERS
HEADERS = ["#", "Đợt", "Khách hàng", "SĐT", "Mặt hàng", "Tổng ước tính (RUB)", "Ngày đặt", "Trạng thái"]
STATUS_LABELS = {"cho_xu_ly": "Chờ xử lý", "da_tao_hoa_don": "Đã tạo hóa đơn", "da_huy": "Đã hủy"}


def _ask_channel_post(parent, default_text: str) -> tuple[str, bool]:
    """Editable draft of the channel post: the owner can change the batch name,
    deadline, contacts or any sentence before it goes out."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("Đăng thông báo lên kênh")
    dialog.resize(560, 320)
    hint = QLabel("Dòng đầu sẽ in đậm. Sửa tên đợt, hạn nhận, người liên hệ... rồi bấm \"Đăng lên kênh\".")
    hint.setWordWrap(True)
    editor = QTextEdit()
    editor.setAcceptRichText(False)
    editor.setPlainText(default_text)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Đăng lên kênh")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout = QVBoxLayout(dialog)
    layout.addWidget(hint)
    layout.addWidget(editor)
    layout.addWidget(buttons)
    accepted = bool(dialog.exec())
    return editor.toPlainText(), accepted


class OnlineOrdersPage(QWidget):
    def __init__(self, conn: sqlite3.Connection, parent=None, kind: str = "all"):
        """kind: "dish" = only pre-order dish orders (no batches, no supplier ordering),
        "grocery" = only dry-goods orders, "all" = both (tests / old layout)."""
        super().__init__(parent)
        self.conn = conn
        self.kind = kind
        self._orders: list[dict] = []

        sync_btn = QPushButton("🔄 Đồng bộ ngay")
        sync_btn.clicked.connect(self.sync_now)
        settings_btn = QPushButton("Cài đặt đồng bộ…")
        settings_btn.clicked.connect(self.open_settings)
        demand_btn = QPushButton("Cần nhập hàng gì?")
        demand_btn.clicked.connect(self.show_demand)
        convert_btn = QPushButton("Tạo hóa đơn từ đơn này")
        convert_btn.clicked.connect(self.convert_selected)
        cancel_btn = QPushButton("Hủy đơn")
        cancel_btn.clicked.connect(self.cancel_selected)

        top = QHBoxLayout()
        top.addWidget(sync_btn)
        top.addWidget(settings_btn)
        top.addWidget(demand_btn)
        top.addStretch()
        detail_btn = QPushButton("🔍 Xem chi tiết")
        detail_btn.clicked.connect(self.show_order_detail)
        top.addWidget(detail_btn)
        top.addWidget(convert_btn)
        top.addWidget(cancel_btn)

        # Second row, separate from the per-order actions above: "chốt
        # đợt" (request #2, lần 19) operates on every pending order at
        # once, roughly every 2 tuần, not on whatever row is selected.
        close_batch_btn = QPushButton("📦 Chốt đợt hàng mới")
        close_batch_btn.clicked.connect(self.close_batch_now)
        review_batch_btn = QPushButton("Duyệt đợt hàng gần nhất…")
        review_batch_btn.clicked.connect(self.review_latest_batch)
        undo_batch_btn = QPushButton("↩ Hoàn tác đợt gần nhất…")
        undo_batch_btn.setToolTip("Chốt nhầm đơn: trả các đơn của đợt gần nhất về \"chưa thuộc đợt nào\" để chốt lại.")
        undo_batch_btn.clicked.connect(self.undo_latest_batch)

        batch_row = QHBoxLayout()
        batch_row.addWidget(close_batch_btn)
        batch_row.addWidget(review_batch_btn)
        batch_row.addWidget(undo_batch_btn)
        remind_btn = QPushButton("⏰ Nhắc khách chưa nhận hàng…")
        remind_btn.setToolTip(
            "Gửi nhắc cho khách đã được báo hàng về từ 1 ngày trở lên mà chưa có hóa đơn (chưa tới nhận)."
        )
        remind_btn.clicked.connect(self.remind_pickup)
        batch_row.addWidget(remind_btn)
        channel_btn = QPushButton("📢 Đăng thông báo \"hàng đã về\" lên kênh…")
        channel_btn.setToolTip(
            "Soạn sẵn bài \"Đơn … đã về!!!\" theo mẫu quen thuộc, cho bạn sửa tên đợt/hạn nhận trước khi đăng lên kênh công khai.\n"
            "Dùng cho mọi đợt hàng về, không cần mở đợt nào."
        )
        channel_btn.clicked.connect(self.post_to_channel)
        batch_row.addWidget(channel_btn)
        batch_row.addStretch()

        if kind == "dish":  # dishes come from no supplier: nothing to batch, order or pick up
            for w in (demand_btn, close_batch_btn, review_batch_btn, undo_batch_btn, remind_btn, channel_btn):
                w.setVisible(False)

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)  # Ctrl/Shift-click: chọn nhiều đơn

        self.table.cellDoubleClicked.connect(self.show_order_detail)
        _sortable(self.table)  # bấm tên cột để xếp, bấm lại để đảo
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(batch_row)
        layout.addWidget(self.table)

        self.refresh()

    def post_to_channel(self):
        today = date.today()
        text, ok = _ask_channel_post(self, build_arrival_post(default_batch_name(today), default_deadline(today)))
        if not ok or not text.strip():
            return
        confirm = QMessageBox.question(
            self, "Đăng lên kênh?",
            "Bài này sẽ hiện CÔNG KHAI trên kênh \"Đồ khô Bách Khoa\" và KHÔNG thể thu hồi từ app. Đăng ngay?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        worker_url, sync_secret = bot_sync_settings()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            post_channel_text(worker_url, sync_secret, text.strip())
        except AnnounceError as e:
            QMessageBox.warning(self, "Không đăng được", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.information(self, "Đã đăng", "Đã đăng thông báo lên kênh.")

    def refresh(self):
        # Chờ xử lý trước (việc cần làm), rồi mới tới đã xử lý/đã hủy, để
        # người dùng không phải lướt qua lịch sử cũ mới thấy việc cần làm.
        pending = list_online_orders(self.conn, status="cho_xu_ly")
        done = [o for o in list_online_orders(self.conn) if o["status"] != "cho_xu_ly"]
        self._orders = [o for o in pending + done if self.kind == "all" or bool(o["preorder"]) == (self.kind == "dish")]

        self.table.setSortingEnabled(False)  # or rows move while being filled
        self.table.setRowCount(len(self._orders))
        for row, o in enumerate(self._orders):
            items_summary = ", ".join(
                f"{line['name_at_order']} x{line['qty']:g}" + (" (đã loại)" if line["excluded"] else "")
                for line in o["lines"]
            )
            values = [
                str(o["id"]),
                order_batch_label(o["batch_id"], o["preorder"]),
                o["customer_label"],
                o["customer_phone"] or "",
                items_summary,
                f"{o['total_estimated']:,}".replace(",", "."),
                o["placed_at"],
                STATUS_LABELS.get(o["status"], o["status"]),
            ]
            keys = {0: o["id"], 1: o["batch_id"] if o["batch_id"] is not None else 10**9, 5: o["total_estimated"], 4: items_summary.casefold()}
            for col, value in enumerate(values):
                item = _SortItem(value, keys.get(col, value.casefold()))
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, o["id"])  # survives sorting
                self.table.setItem(row, col, item)
        self.table.setSortingEnabled(True)  # re-sorts by the column last clicked
        self.table.resizeColumnsToContents()
        # Mặt hàng có thể rất dài: giữ cột vừa phải để luôn thấy cột Trạng thái;
        # xem đủ bằng nút "Xem chi tiết" (hoặc bấm đúp dòng).
        self.table.setColumnWidth(ITEMS_COL, min(self.table.columnWidth(ITEMS_COL), 260))

    def show_order_detail(self, *_):
        order = self._selected_order()
        if order is None:
            QMessageBox.information(self, "Chưa chọn đơn", "Bấm chọn một đơn trong bảng trước.")
            return
        lines = "\n".join(
            f"• {line['name_at_order']}: {line['qty']:g}" + (" (đã loại)" if line["excluded"] else "")
            for line in order["lines"]
        )
        QMessageBox.information(
            self, f"Đơn #{order['id']} — {order['customer_label']}",
            f"{lines}\n\nTổng ước tính: {order['total_estimated']:,} ₽".replace(",", "."),
        )

    def _selected_order(self) -> dict | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 0)
        order_id = cell.data(Qt.ItemDataRole.UserRole) if cell is not None else None
        return next((o for o in self._orders if o["id"] == order_id), None)  # rows may be sorted

    def remind_pickup(self):
        pending = prepare_pickup_reminders(self.conn)
        if not pending:
            QMessageBox.information(
                self, "Không có ai cần nhắc",
                "Không có khách nào được báo hàng về từ 1 ngày trở lên mà vẫn chưa có hóa đơn.",
            )
            return
        names = "\n".join(f"- {m['customer_label']}" for m in pending)
        confirm = QMessageBox.question(
            self, "Nhắc khách?",
            f"Sẽ gửi tin nhắc tới {len(pending)} khách chưa tới nhận hàng:\n{names}\n\n"
            "KHÔNG thể thu hồi sau khi gửi. Gửi ngay?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        worker_url, sync_secret = bot_sync_settings()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = send_pickup_reminders(self.conn, worker_url, sync_secret)
        except NotifyError as e:
            QMessageBox.warning(self, "Không gửi được", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        msg = f"Đã gửi {len(result['sent'])} tin nhắc."
        if result["failed"]:
            fails = "\n".join(f"- {f['customer_label']}: {f['error']}" for f in result["failed"])
            msg += f"\n\n{len(result['failed'])} khách gửi KHÔNG thành công, cần tự liên hệ:\n{fails}"
        QMessageBox.information(self, "Đã gửi", msg)

    def sync_now(self):
        worker_url, sync_secret = bot_sync_settings()
        if not worker_url or not sync_secret:
            QMessageBox.information(
                self,
                "Chưa cài đặt đồng bộ",
                'Bấm "Cài đặt đồng bộ…" trước, dán Worker URL và Mã đồng bộ (xem bot/README.md).',
            )
            return
        # sync_from_bot() is a blocking socket call on the UI thread --
        # not fixed here (would need a worker thread), but at least
        # give a visible sign that the app is doing something instead
        # of looking frozen on a slow/throttled connection.
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            inserted = sync_from_bot(self.conn, worker_url, sync_secret)
        except SyncError as e:
            QMessageBox.warning(self, "Không đồng bộ được", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        auto_step(self.conn, worker_url, sync_secret)  # star ratings: queue, push, pull votes (never raises)
        self.refresh()
        if inserted > 0:
            QMessageBox.information(self, "Đã đồng bộ", f"Có {inserted} đơn hàng mới.")
        else:
            QMessageBox.information(self, "Đã đồng bộ", "Không có đơn hàng mới.")

    def open_settings(self):
        worker_url, sync_secret = bot_sync_settings()
        dialog = BotSyncSettingsDialog(self, worker_url, sync_secret)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            set_bot_sync_settings(*dialog.values())

    def show_demand(self):
        # pending_demand_by_code() sums every order still 'cho_xu_ly' and
        # not yet in a batch -- if "Chốt đợt hàng mới" is never used (the
        # case so far, batch_id always NULL), this list IS every pending
        # order, so this screen doubles as the actual "what to order from
        # the supplier" view. Switch to "Duyệt đợt hàng gần nhất…" once
        # batches start getting used (lets items be struck per-batch when
        # the supplier can't fulfil them).
        # Orders clicked in the table (Ctrl/Shift-click) -> gather exactly those,
        # whatever batch they are in; nothing clicked -> the old "not yet batched" list.
        picked = []
        for index in self.table.selectionModel().selectedRows():
            cell = self.table.item(index.row(), 0)
            if cell is not None:
                picked.append(cell.data(Qt.ItemDataRole.UserRole))
        demand = pending_demand_by_code(self.conn, picked) if picked else pending_demand_by_code(self.conn)
        dialog = QDialog(self)
        dialog.setWindowTitle("Cần nhập hàng gì?")
        dialog.resize(960, 680)

        layout = QVBoxLayout(dialog)
        if picked:
            hint = QLabel(f"Gom đồ của {len(picked)} đơn bạn đang chọn (không kể đơn đã hủy, món đặt trước).")
        else:
            hint = QLabel(
                'Đang không chọn đơn nào nên bảng này là các đơn CHƯA chốt vào đợt. Muốn gom đồ của đơn đã chốt đợt '
                "(hàng chưa về), bấm chọn các đơn đó trong bảng (giữ Ctrl hoặc Shift để chọn nhiều) rồi bấm lại nút này."
            )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        if not demand:
            layout.addWidget(QLabel("Không có mặt hàng đồ khô nào để nhập (đơn đã hủy và món đặt trước không tính)." if picked else "Không có đơn đồ khô nào đang chờ xử lý, chưa thuộc đợt nào (món đặt trước không tính)."))
        else:
            lines = supplier_order_lines(self.conn, demand)
            layout.addWidget(
                QLabel(f"{len(lines)} mặt hàng -- số lượng nhập đã quy đổi ra bao/thùng, làm tròn LÊN:")
            )
            headers = ["STT", "Mã hàng", "Tên hàng", "Số lượng nhập", "Đơn vị", "Quy cách", "Khách đặt"]
            table = QTableWidget(len(lines), len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.verticalHeader().setVisible(False)
            table.setAlternatingRowColors(True)
            bold = table.font()
            bold.setBold(True)
            for row, line in enumerate(lines):
                values = [
                    str(row + 1),
                    line["code"],
                    line["name"],
                    line["order_qty"],
                    line["order_unit"],
                    line["spec"],
                    line["customer_qty"],
                ]
                for col, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if col in (0, 3, 6):
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    if col in (3, 4):
                        item.setFont(bold)
                    table.setItem(row, col, item)
            table.resizeColumnsToContents()
            table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            layout.addWidget(table, 1)

            copy_row = QHBoxLayout()
            copy_btn = QPushButton("📋 Copy để gửi NCC (mỗi món 1 dòng)")
            copy_btn.clicked.connect(lambda: self._copy_order_text(demand_order_text(self.conn, demand)))
            copy_row.addWidget(copy_btn)
            copy_tsv_btn = QPushButton("📋 Copy dạng bảng (dán vào Excel)")
            copy_tsv_btn.clicked.connect(lambda: self._copy_table_text(demand_order_tsv(self.conn, demand)))
            copy_row.addWidget(copy_tsv_btn)
            layout.addLayout(copy_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def _copy_order_text(self, text: str) -> None:
        QApplication.clipboard().setText(text)
        QMessageBox.information(self, "Đã copy", "Đã copy nội dung -- dán (Ctrl+V) vào tin nhắn gửi nhà cung cấp.")

    def _copy_table_text(self, text: str) -> None:
        QApplication.clipboard().setText(text)
        QMessageBox.information(self, "Đã copy", "Đã copy bảng -- dán (Ctrl+V) vào Excel, mỗi thông tin vào 1 cột.")

    def convert_selected(self):
        order = self._selected_order()
        if order is None:
            return
        if order["status"] != "cho_xu_ly":
            QMessageBox.information(self, "Đơn đã xử lý", "Đơn này đã tạo hóa đơn hoặc đã hủy rồi.")
            return

        customers = list_customers(self.conn, active_only=True)
        preselected = linked_customer_id(self.conn, order["telegram_chat_id"])
        if preselected is not None and any(c["id"] == preselected for c in customers):
            # Đã từng chốt khách này với đúng chat Telegram này trước đây --
            # hỏi lại 1 câu xác nhận nhanh thay vì bắt tìm lại trong danh sách.
            name = next(c["name"] for c in customers if c["id"] == preselected)
            confirm = QMessageBox.question(
                self,
                "Dùng khách hàng cũ?",
                f'Đơn trước của chat Telegram này đã gắn với khách "{name}". Dùng lại khách này?',
            )
            if confirm == QMessageBox.StandardButton.Yes:
                customer_id = preselected
            else:
                customer_id = self._pick_customer(customers, order)
                if customer_id is None:
                    return
        else:
            customer_id = self._pick_customer(customers, order)
            if customer_id is None:
                return

        try:
            invoice_id, dropped, excluded = convert_to_invoice(self.conn, order["id"], customer_id)
        except ValueError as e:
            QMessageBox.information(self, "Không còn gì để lên hóa đơn", str(e))
            return
        self.refresh()
        if excluded:
            QMessageBox.information(
                self,
                "Có mặt hàng đã bị loại ở đợt hàng",
                f"Các mã sau đã bị loại (hết hàng, duyệt ở đợt hàng) nên không có trong hóa đơn: {', '.join(excluded)}",
            )
        if dropped:
            QMessageBox.warning(
                self,
                "Có mặt hàng không nhận diện được",
                f"Các mã sau không còn trong danh mục, chưa được thêm vào hóa đơn: {', '.join(dropped)}",
            )
        dialog = InvoiceEditorDialog(self, self.conn, invoice_id)
        dialog.exec()
        self.refresh()

    def _pick_customer(self, customers: list[dict], order: dict) -> int | None:
        picker = CustomerPickerDialog(
            self, self.conn, customers, suggested_name=order["customer_label"], suggested_phone=order["customer_phone"] or ""
        )
        if picker.exec() != QDialog.DialogCode.Accepted or picker.selected_customer_id is None:
            return None
        return picker.selected_customer_id

    def cancel_selected(self):
        order = self._selected_order()
        if order is None:
            return
        if order["status"] != "cho_xu_ly":
            return
        confirm = QMessageBox.question(self, "Hủy đơn?", f'Hủy đơn của "{order["customer_label"]}"?')
        if confirm == QMessageBox.StandardButton.Yes:
            mark_cancelled(self.conn, order["id"])
            self.refresh()

    def close_batch_now(self):
        # Sync first (best-effort) so an order the customer already
        # placed but the app hasn't pulled in yet still gets a chance to
        # land in THIS batch instead of waiting an extra ~2 weeks for no
        # reason -- see close_batch's docstring for why this isn't airtight.
        worker_url, sync_secret = bot_sync_settings()
        if worker_url and sync_secret:
            try:
                sync_from_bot(self.conn, worker_url, sync_secret)
            except SyncError:
                pass  # không chặn việc chốt đợt chỉ vì lỗi mạng tạm thời

        candidates = [
            o for o in list_online_orders(self.conn) if o["batch_id"] is None and not o["preorder"] and o["status"] != "da_huy"
        ]
        if not candidates:
            QMessageBox.information(self, "Không có đơn để chốt", "Không có đơn đồ khô nào (chưa hủy) chưa thuộc đợt nào (món đặt trước không tính vào đợt).")
            return
        # Every row the owner selected (Ctrl/Shift-click) is pre-ticked; nothing selected = all.
        picked = set()
        for index in self.table.selectionModel().selectedRows():
            cell = self.table.item(index.row(), 0)
            if cell is not None:
                picked.add(cell.data(Qt.ItemDataRole.UserRole))
        picked &= {o["id"] for o in candidates}
        preselected = picked or None
        chosen = self._choose_orders_to_close(candidates, preselected)
        if not chosen:
            return
        confirm = QMessageBox.question(
            self,
            "Chốt đợt hàng mới?",
            f"Sẽ gộp {len(chosen)} đơn bạn vừa chọn vào 1 đợt hàng mới. "
            f"{len(candidates) - len(chosen)} đơn còn lại giữ nguyên, chờ đợt kế tiếp. Tiếp tục?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        batch_id = close_batch(self.conn, chosen)
        self.refresh()
        QMessageBox.information(
            self,
            "Đã chốt đợt hàng",
            f'Đợt #{batch_id} đã chốt {len(chosen)} đơn. Bấm "Duyệt đợt hàng gần nhất…" để xem cần nhập gì '
            'và loại mặt hàng nhà cung cấp không có. Chốt nhầm thì bấm "Hoàn tác đợt gần nhất…".',
        )

    def _choose_orders_to_close(self, candidates: list[dict], preselected: set[int] | None) -> list[int]:
        """Tick-list of the orders to close: nothing is taken that the owner did not
        see. Pre-ticks the order selected in the table, or all when none is."""
        dialog = ChooseOrdersDialog(self, candidates, preselected)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return []
        return dialog.chosen_ids()

    def undo_latest_batch(self):
        batches = list_batches(self.conn)
        if not batches:
            QMessageBox.information(self, "Chưa có đợt hàng", "Chưa có đợt hàng nào để hoàn tác.")
            return
        batch_id = batches[0]["id"]
        count = self.conn.execute("SELECT COUNT(*) FROM online_orders WHERE batch_id = ?", (batch_id,)).fetchone()[0]
        confirm = QMessageBox.question(
            self,
            "Hoàn tác đợt hàng?",
            f"Đợt #{batch_id} đang có {count} đơn. Hoàn tác sẽ trả hết các đơn này về \"chưa thuộc đợt nào\" "
            "(các mặt hàng đã loại khi duyệt đợt cũng được khôi phục), rồi bạn bấm \"Chốt đợt hàng mới\" và chọn lại đúng đơn cần. "
            "Tiếp tục?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            ids = undo_batch(self.conn, batch_id)
        except ValueError as e:
            QMessageBox.information(self, "Không hoàn tác được", str(e))
            return
        self.refresh()
        QMessageBox.information(self, "Đã hoàn tác", f"Đã trả {len(ids)} đơn về chưa thuộc đợt nào. Lần chốt kế tiếp sẽ dùng lại số đợt đó.")

    def review_latest_batch(self):
        batches = list_batches(self.conn)
        if not batches:
            QMessageBox.information(self, "Chưa có đợt hàng", 'Bấm "📦 Chốt đợt hàng mới" trước để tạo đợt hàng đầu tiên.')
            return
        dialog = BatchReviewDialog(self, self.conn, batches[0]["id"])
        dialog.exec()
        self.refresh()


class ChooseOrdersDialog(QDialog):
    """"Chốt đợt": one tick per order, with who and what, so the owner sees exactly
    what goes into the batch."""

    def __init__(self, parent, orders: list[dict], preselected: set[int] | None):
        super().__init__(parent)
        self.setWindowTitle("Chọn các đơn để chốt đợt")
        self.resize(720, 520)
        hint = QLabel("Tích vào những đơn muốn chốt vào đợt này. Đơn không tích sẽ chờ đợt sau.")
        hint.setWordWrap(True)
        self.list = QListWidget()
        for o in orders:
            items = ", ".join(f"{l['name_at_order']} x{l['qty']:g}" for l in o["lines"])
            item = QListWidgetItem(f"#{o['id']} — {o['customer_label']}  ({o['placed_at'][:10]})\n    {items}")
            item.setData(Qt.ItemDataRole.UserRole, o["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            ticked = preselected is None or o["id"] in preselected
            item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        all_btn = QPushButton("Tích hết")
        none_btn = QPushButton("Bỏ tích hết")
        all_btn.clicked.connect(lambda: self._set_all(Qt.CheckState.Checked))
        none_btn.clicked.connect(lambda: self._set_all(Qt.CheckState.Unchecked))
        row = QHBoxLayout()
        row.addWidget(all_btn)
        row.addWidget(none_btn)
        row.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Chốt các đơn đã tích")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addLayout(row)
        layout.addWidget(self.list)
        layout.addWidget(buttons)

    def _set_all(self, state):
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(state)

    def chosen_ids(self) -> list[int]:
        return [
            self.list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.list.count())
            if self.list.item(i).checkState() == Qt.CheckState.Checked
        ]

    def _accept(self):
        if not self.chosen_ids():
            QMessageBox.information(self, "Chưa tích đơn nào", "Tích ít nhất 1 đơn để chốt.")
            return
        self.accept()


class BatchReviewDialog(QDialog):
    """Lets the owner strike an item the supplier doesn't have from
    every pending order in a batch at once (request #1), instead of
    hunting through orders one by one -- and undo it on a misclick."""

    def __init__(self, parent, conn: sqlite3.Connection, batch_id: int):
        super().__init__(parent)
        self.conn = conn
        self.batch_id = batch_id
        self.setWindowTitle(f"Duyệt đợt hàng #{batch_id}")
        self.resize(672, 672)  # 560x560 * 1.2 (request #3, lần 19)

        hint = QLabel(
            "Loại 1 mặt hàng sẽ bỏ nó khỏi MỌI đơn trong đợt này (khách chỉ nhận + trả tiền phần còn lại); "
            "chọn 1 mặt hàng ở bảng dưới và bấm 'Khôi phục' nếu loại nhầm."
        )
        hint.setWordWrap(True)

        self.demand_table = QTableWidget(0, 4)
        self.demand_table.setHorizontalHeaderLabels(["Mã hàng", "Tên", "Tổng SL chờ", "Số đơn"])
        self.demand_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.demand_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        exclude_btn = QPushButton("Loại mặt hàng này (hết hàng)")
        exclude_btn.clicked.connect(self._exclude_selected)

        self.excluded_table = QTableWidget(0, 3)
        self.excluded_table.setHorizontalHeaderLabels(["Mã hàng", "Tên", "Số đơn bị ảnh hưởng"])
        self.excluded_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.excluded_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        restore_btn = QPushButton("Khôi phục mặt hàng đã chọn")
        restore_btn.clicked.connect(self._restore_selected)

        # "Hàng đã về" (request 25/10/2026): nối đợt này với (các) hóa
        # đơn NCC thật sự giao hàng, rồi gửi DM riêng cho từng khách --
        # xem shop.core.arrival_notify.
        self.invoices_list = QListWidget()
        link_invoice_btn = QPushButton("Nối với hóa đơn NCC…")
        link_invoice_btn.clicked.connect(self._link_invoice)
        unlink_invoice_btn = QPushButton("Gỡ hóa đơn đã chọn")
        unlink_invoice_btn.clicked.connect(self._unlink_invoice)
        notify_btn = QPushButton("📨 Kiểm tra & gửi thông báo khách hàng…")
        notify_btn.clicked.connect(self._check_and_notify)
        invoice_buttons = QHBoxLayout()
        invoice_buttons.addWidget(link_invoice_btn)
        invoice_buttons.addWidget(unlink_invoice_btn)

        close_btn = QPushButton("Đóng")
        close_btn.clicked.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(QLabel("Cần nhập hàng (chưa loại):"))
        layout.addWidget(self.demand_table)
        layout.addWidget(exclude_btn)
        layout.addWidget(QLabel("Đã loại khỏi đợt này:"))
        layout.addWidget(self.excluded_table)
        layout.addWidget(restore_btn)
        layout.addWidget(QLabel("Hóa đơn nhà cung cấp đã nối với đợt này (hàng thật sự đã về):"))
        layout.addWidget(self.invoices_list)
        layout.addLayout(invoice_buttons)
        layout.addWidget(notify_btn)
        layout.addWidget(close_btn)

        self.refresh()

    def refresh(self):
        self._demand = batch_demand_by_code(self.conn, self.batch_id)
        self.demand_table.setRowCount(len(self._demand))
        for row, d in enumerate(self._demand):
            for col, value in enumerate([d["code"], d["name"], f"{d['total_qty']:g}", str(d["order_count"])]):
                self.demand_table.setItem(row, col, QTableWidgetItem(value))
        self.demand_table.resizeColumnsToContents()

        self._excluded = batch_excluded_codes(self.conn, self.batch_id)
        self.excluded_table.setRowCount(len(self._excluded))
        for row, d in enumerate(self._excluded):
            for col, value in enumerate([d["code"], d["name"], str(d["order_count"])]):
                self.excluded_table.setItem(row, col, QTableWidgetItem(value))
        self.excluded_table.resizeColumnsToContents()

        self._linked_invoices = batch_linked_invoices(self.conn, self.batch_id)
        self.invoices_list.clear()
        for inv in self._linked_invoices:
            label = inv["invoice_number"] or f"(chưa đặt số) #{inv['id']}"
            applied = "đã áp dụng giá" if inv["applied_at"] else "CHƯA áp dụng giá"
            item = QListWidgetItem(f"{label} -- {inv['invoice_date'] or '?'} -- {applied}")
            item.setData(Qt.ItemDataRole.UserRole, inv["id"])
            self.invoices_list.addItem(item)

    def _exclude_selected(self):
        row = self.demand_table.currentRow()
        if row < 0 or row >= len(self._demand):
            return
        code = self._demand[row]["code"]
        confirm = QMessageBox.question(
            self, "Loại mặt hàng?", f'Loại "{code}" khỏi mọi đơn trong đợt này? Khách sẽ không bị tính tiền món này.'
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        affected = set_code_excluded(self.conn, self.batch_id, code, excluded=True)
        self.refresh()
        QMessageBox.information(self, "Đã loại", f"Đã loại khỏi {len(affected)} đơn hàng.")

    def _restore_selected(self):
        row = self.excluded_table.currentRow()
        if row < 0 or row >= len(self._excluded):
            return
        code = self._excluded[row]["code"]
        affected = set_code_excluded(self.conn, self.batch_id, code, excluded=False)
        self.refresh()
        QMessageBox.information(self, "Đã khôi phục", f"Đã khôi phục ở {len(affected)} đơn hàng.")

    def _link_invoice(self):
        already_linked = {inv["id"] for inv in self._linked_invoices}
        candidates = [inv for inv in list_invoices(self.conn) if inv["order_batch_id"] is None]
        if not candidates:
            QMessageBox.information(
                self, "Không có hóa đơn để nối",
                "Không có hóa đơn nhà cung cấp nào chưa nối với đợt khác. "
                "Nhập hóa đơn ở tab \"Hóa đơn nhà cung cấp\" trước (chụp ảnh hoặc dùng /hangve).",
            )
            return
        labels = [
            f"{inv['invoice_number'] or '(chưa đặt số)'} -- {inv['invoice_date'] or '?'} -- #{inv['id']}"
            for inv in candidates
        ]
        label, ok = QInputDialog.getItem(self, "Nối với hóa đơn NCC", "Chọn hóa đơn:", labels, editable=False)
        if not ok:
            return
        invoice = candidates[labels.index(label)]
        if not invoice["applied_at"]:
            confirm = QMessageBox.question(
                self, "Hóa đơn chưa áp dụng giá",
                "Hóa đơn này CHƯA bấm \"Áp dụng giá mới vào danh mục\" -- vẫn nối được, nhưng nên hoàn tất "
                "khớp mã hàng trước khi kiểm tra thiếu/thừa, nếu không số liệu có thể sai. Vẫn nối?",
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
        link_invoice_to_batch(self.conn, invoice["id"], self.batch_id)
        self.refresh()

    def _unlink_invoice(self):
        item = self.invoices_list.currentItem()
        if item is None:
            return
        invoice_id = item.data(Qt.ItemDataRole.UserRole)
        unlink_invoice_from_batch(self.conn, invoice_id)
        self.refresh()

    def _check_and_notify(self):
        if not self._linked_invoices:
            QMessageBox.information(
                self, "Chưa nối hóa đơn NCC",
                "Nối ít nhất 1 hóa đơn nhà cung cấp với đợt này trước (hàng thật sự đã về), "
                "rồi mới gửi thông báo cho khách.",
            )
            return

        _delivered, incomplete = batch_delivered_by_code(self.conn, self.batch_id)
        if incomplete > 0:
            QMessageBox.warning(
                self, "Hóa đơn chưa khớp đủ",
                f"Có {incomplete} dòng trong (các) hóa đơn NCC đã nối chưa khớp mã hàng hoặc chưa ghi số lượng -- "
                "số liệu thiếu/thừa sẽ không chính xác. Mở hóa đơn đó (tab \"Hóa đơn nhà cung cấp\"), "
                "hoàn tất khớp/gõ số lượng rồi quay lại đây.",
            )
            return

        shortage = batch_shortage_report(self.conn, self.batch_id)
        if shortage:
            dialog = _ShortageReconcileDialog(self, self.conn, self.batch_id, shortage)
            dialog.exec()

        pending = len(
            [o for o in list_online_orders(self.conn, status="cho_xu_ly")
             if o["batch_id"] == self.batch_id and o["arrival_notified_at"] is None and not o["preorder"]]
        )
        if pending == 0:
            QMessageBox.information(self, "Không có gì để gửi", "Mọi khách trong đợt này đã được thông báo rồi.")
            return
        confirm = QMessageBox.question(
            self, "Gửi thông báo?",
            f"Sẽ gửi {pending} tin nhắn Telegram riêng cho {pending} khách, báo hàng đã về. "
            "KHÔNG thể thu hồi sau khi gửi. Gửi ngay?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        worker_url, sync_secret = bot_sync_settings()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = send_arrival_notifications(self.conn, self.batch_id, worker_url, sync_secret)
        except NotifyError as e:
            QMessageBox.warning(self, "Không gửi được", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()

        msg = f"Đã gửi {len(result['sent'])} tin."
        if result["failed"]:
            names = "\n".join(f"- {f['customer_label']}: {f['error']}" for f in result["failed"])
            msg += f"\n\n{len(result['failed'])} khách gửi KHÔNG thành công, cần tự liên hệ:\n{names}"
        QMessageBox.information(self, "Đã gửi thông báo", msg)
        self.refresh()


class _ShortageReconcileDialog(QDialog):
    """Opened when batch_shortage_report() found a mismatch between what
    was ordered and what the linked supplier invoice(s) show as
    delivered -- request 25/10/2026 ("tôi sẽ cần tinh chỉnh lại các đơn
    của khách... thiếu hay thừa"). NOT automatic reallocation: the owner
    picks which customer's line to adjust, one at a time."""

    def __init__(self, parent, conn: sqlite3.Connection, batch_id: int, shortage: list[dict]):
        super().__init__(parent)
        self.conn = conn
        self.batch_id = batch_id
        self.setWindowTitle("Đối chiếu thiếu/thừa với hóa đơn NCC")
        self.resize(720, 600)

        hint = QLabel(
            "Chênh lệch dương = thiếu (về ít hơn tổng đã đặt), âm = thừa. "
            "Chọn 1 mặt hàng để xem từng đơn khách, rồi sửa số lượng hoặc loại khỏi đơn đó nếu cần. "
            "Mặt hàng khớp đủ không hiện ở đây -- không cần chỉnh gì."
        )
        hint.setWordWrap(True)

        self.shortage_table = QTableWidget(0, 5)
        self.shortage_table.setHorizontalHeaderLabels(["Mã hàng", "Tên", "Đã đặt", "Đã về", "Chênh lệch"])
        self.shortage_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.shortage_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.shortage_table.currentCellChanged.connect(lambda *_: self._refresh_lines())

        self.lines_table = QTableWidget(0, 4)
        self.lines_table.setHorizontalHeaderLabels(["Khách hàng", "SL hiện tại", "SL khách đặt ban đầu", "Trạng thái"])
        self.lines_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.lines_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)

        edit_qty_btn = QPushButton("Sửa số lượng dòng đã chọn…")
        edit_qty_btn.clicked.connect(self._edit_qty)
        toggle_exclude_btn = QPushButton("Loại / Khôi phục dòng đã chọn")
        toggle_exclude_btn.clicked.connect(self._toggle_exclude)
        done_btn = QPushButton("Xong")
        done_btn.clicked.connect(self.accept)

        line_buttons = QHBoxLayout()
        line_buttons.addWidget(edit_qty_btn)
        line_buttons.addWidget(toggle_exclude_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.shortage_table)
        layout.addWidget(QLabel("Từng đơn khách cho mặt hàng đã chọn ở trên:"))
        layout.addWidget(self.lines_table)
        layout.addLayout(line_buttons)
        layout.addWidget(done_btn)

        self._set_shortage(shortage)

    def _set_shortage(self, shortage: list[dict]):
        self._shortage = shortage
        self.shortage_table.setRowCount(len(shortage))
        for row, s in enumerate(shortage):
            values = [s["code"], s["name"], f"{s['ordered']:g}", f"{s['delivered']:g}", f"{s['diff']:+g}"]
            for col, value in enumerate(values):
                self.shortage_table.setItem(row, col, QTableWidgetItem(value))
        self.shortage_table.resizeColumnsToContents()
        self._refresh_lines()

    def _selected_code(self) -> str | None:
        row = self.shortage_table.currentRow()
        if row < 0 or row >= len(self._shortage):
            return None
        return self._shortage[row]["code"]

    def _refresh_lines(self):
        code = self._selected_code()
        self._lines = list_batch_order_lines_for_code(self.conn, self.batch_id, code) if code else []
        self.lines_table.setRowCount(len(self._lines))
        for row, l in enumerate(self._lines):
            status = "Đã loại" if l["excluded"] else "Bình thường"
            values = [
                l["customer_label"],
                f"{l['qty']:g}",
                f"{l['original_qty']:g}" if l["original_qty"] is not None else "",
                status,
            ]
            for col, value in enumerate(values):
                self.lines_table.setItem(row, col, QTableWidgetItem(value))
        self.lines_table.resizeColumnsToContents()

    def _edit_qty(self):
        row = self.lines_table.currentRow()
        if row < 0 or row >= len(self._lines):
            return
        line = self._lines[row]
        new_qty, ok = QInputDialog.getDouble(
            self, "Sửa số lượng", f"Số lượng mới cho {line['customer_label']}:", value=line["qty"], min=0.01, decimals=2
        )
        if not ok:
            return
        set_order_line_qty(self.conn, line["line_id"], new_qty)
        self._refresh_lines()

    def _toggle_exclude(self):
        row = self.lines_table.currentRow()
        if row < 0 or row >= len(self._lines):
            return
        line = self._lines[row]
        set_order_line_excluded(self.conn, line["line_id"], not line["excluded"])
        self._refresh_lines()
