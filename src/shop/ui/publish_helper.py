"""The one place the UI pushes the live website: used by "Cập nhật website giá"
and by every "Cập nhật website ngay?" question. The question defaults to No, a
stray Enter must not publish."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from shop.tools import publish_site as site

_SUCCESS_PREFIXES = ("Đã cập nhật", "Giá và trang web không có gì thay đổi")


def publish_now(parent) -> bool:
    """True when the website is up to date afterwards."""
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        message = site.publish()
    except Exception as exc:  # no network, git failure... surface, never crash
        QApplication.restoreOverrideCursor()
        QMessageBox.critical(
            parent,
            "Không cập nhật được website",
            "Kiểm tra mạng (có thể cần VPN) rồi bấm \"Cập nhật website giá\" ở tab Danh mục hàng. "
            f"Dữ liệu trong app không bị ảnh hưởng.\n\nChi tiết: {exc}",
        )
        return False
    QApplication.restoreOverrideCursor()
    QMessageBox.information(parent, "Website giá", message)
    return message.startswith(_SUCCESS_PREFIXES)


def ask_publish(parent, intro: str) -> bool:
    answer = QMessageBox.question(
        parent,
        "Cập nhật website?",
        f"{intro}\n\nCập nhật website ngay bây giờ? (đẩy mọi thay đổi trong danh mục lên trang khách đang xem)",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes and publish_now(parent)
