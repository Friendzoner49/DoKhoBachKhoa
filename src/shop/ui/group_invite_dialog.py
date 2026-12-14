"""Hộp thoại "Đăng thư mời vào nhóm": tích món, xem/sửa bài, bấm Đăng. Không có gì tự đăng."""
import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QTextEdit,
    QVBoxLayout,
)

from shop.core.channel_announce import AnnounceError
from shop.core.group_invite import build_invite, invite_photos, post_group_invite
from shop.core.products import deadline_passed, list_products
from shop.core.stock import remaining
from shop.paths import bot_sync_settings, site_repo_dir


def open_dishes(conn: sqlite3.Connection) -> list[tuple[str, str, list[str]]]:
    """(tên hiện, mã đại diện, mọi mã cùng món) cho các món đang nhận đặt."""
    groups: dict[str, list[dict]] = {}
    for p in list_products(conn):
        if not p.get("sale_until") or deadline_passed(p) or not p["in_stock"]:
            continue
        groups.setdefault(p.get("option_group") or p["code"], []).append(p)
    out = []
    for key, members in groups.items():
        if all(remaining(conn, m) == 0 for m in members):
            continue
        name = members[0].get("option_group") or members[0]["name"]
        out.append((name, members[0]["code"], [m["code"] for m in members]))
    return sorted(out, key=lambda t: t[0].casefold())


class GroupInviteDialog(QDialog):
    def __init__(self, conn: sqlite3.Connection, parent=None, preselect: str | None = None):
        super().__init__(parent)
        self.conn = conn
        self.setWindowTitle("Đăng thư mời vào nhóm")
        self.resize(620, 640)
        hint = QLabel(
            "Tích các món muốn mời. Bài tự điền giá, số suất còn lại và hạn đặt (lấy hạn sớm nhất); "
            "ảnh là ảnh của từng món, chữ nằm phía trên ảnh. Chữ nằm giữa hai cặp dấu ** sẽ in đậm. "
            "Chọn món xong mới sửa chữ, vì đổi tích sẽ viết lại bài."
        )
        hint.setWordWrap(True)
        self.dishes = open_dishes(conn)
        self.list = QListWidget()
        for name, code, codes in self.dishes:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if preselect in codes else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, codes)
            self.list.addItem(item)
        self.list.setMaximumHeight(150)
        self.list.itemChanged.connect(lambda _i: self._rebuild())
        self.photo_label = QLabel()
        self.editor = QTextEdit()
        self.editor.setAcceptRichText(False)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.post_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.post_button.setText("Đăng vào nhóm")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        buttons.accepted.connect(self._post)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.list)
        layout.addWidget(self.photo_label)
        layout.addWidget(self.editor, 1)
        layout.addWidget(buttons)
        self._rebuild()

    def _codes(self) -> list[str]:
        out: list[str] = []
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.data(Qt.ItemDataRole.UserRole)[0])
        return out

    def _rebuild(self):
        codes = self._codes()
        if not codes:
            self.editor.setPlainText("")
            self.photo_label.setText("Chưa tích món nào.")
            self.post_button.setEnabled(False)
            return
        self.editor.setPlainText(build_invite(self.conn, codes))
        photos = invite_photos(self.conn, codes, site_repo_dir() / "images")
        self.photo_label.setText(f"Kèm {len(photos)} ảnh món." if photos else "⚠ Các món này chưa có ảnh: bài chỉ có chữ.")
        self.post_button.setEnabled(True)

    def _post(self):
        text = self.editor.toPlainText().strip()
        codes = self._codes()
        if not text or not codes:
            return
        confirm = QMessageBox.question(
            self, "Đăng vào nhóm?",
            "Bài này sẽ hiện trong nhóm cư dân và KHÔNG thể thu hồi từ app. Đăng ngay?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        worker_url, sync_secret = bot_sync_settings()
        photos = invite_photos(self.conn, codes, site_repo_dir() / "images")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            post_group_invite(worker_url, sync_secret, text, photos)
        except AnnounceError as exc:
            QMessageBox.warning(self, "Không đăng được", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.information(self, "Đã đăng", "Đã đăng thư mời vào nhóm.")
        self.accept()
