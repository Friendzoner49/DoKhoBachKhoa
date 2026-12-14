# FILE: tests/test_image_zoom_ui.py
"""_ImageZoomDialog: con lăn chuột zoom thẳng (không cần Ctrl) quanh điểm dưới
con trỏ; giữ chuột giữa kéo để di chuyển; chuột trái không làm gì."""
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication

from shop.ui.supplier_invoice_dialog import _ImageZoomDialog


@pytest.fixture
def dialog(qapp):
    pixmap = QPixmap(2000, 3000)
    pixmap.fill(QColor("white"))
    dlg = _ImageZoomDialog(None, pixmap, "Ảnh hóa đơn")
    dlg.show()
    qapp.processEvents()
    yield dlg
    dlg.close()


def _wheel(dlg, steps, at=QPoint(100, 80)):
    view = dlg.scroll.viewport()
    event = QWheelEvent(
        QPointF(at),
        QPointF(view.mapToGlobal(at)),
        QPoint(0, 0),
        QPoint(0, 120 * steps),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,  # không giữ Ctrl
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(view, event)


def _mouse(dlg, kind, at, button, buttons):
    view = dlg.scroll.viewport()
    event = QMouseEvent(kind, QPointF(at), QPointF(view.mapToGlobal(at)), button, buttons, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(view, event)


def _at_100_percent(dlg, qapp, h=500, v=500):
    dlg._set_zoom(1.0)
    qapp.processEvents()
    bar_h, bar_v = dlg.scroll.horizontalScrollBar(), dlg.scroll.verticalScrollBar()
    bar_h.setValue(h)
    bar_v.setValue(v)
    assert (bar_h.value(), bar_v.value()) == (h, v), "khung xem quá to: thanh cuộn không tới được vị trí thử"
    return bar_h, bar_v


def test_wheel_up_zooms_in_without_ctrl(dialog):
    before = dialog._zoom
    _wheel(dialog, 1)
    assert dialog._zoom == pytest.approx(min(before * 1.25, 4.0))
    assert dialog.zoom_label.text() == f"{dialog._zoom * 100:.0f}%"


def test_wheel_down_zooms_out(dialog, qapp):
    dialog._set_zoom(1.0)
    _wheel(dialog, -1)
    assert dialog._zoom == pytest.approx(1 / 1.25)


def test_zoom_stays_between_limits(dialog):
    dialog._set_zoom(4.0)
    _wheel(dialog, 1)
    assert dialog._zoom == pytest.approx(4.0)
    dialog._set_zoom(0.1)
    _wheel(dialog, -1)
    assert dialog._zoom == pytest.approx(0.1)


def test_point_under_the_pointer_stays_put(dialog, qapp):
    bar_h, bar_v = _at_100_percent(dialog, qapp)
    pointer = QPoint(100, 80)
    picture_x = (bar_h.value() + pointer.x()) / dialog._zoom  # 600
    picture_y = (bar_v.value() + pointer.y()) / dialog._zoom  # 580

    _wheel(dialog, 1, at=pointer)
    qapp.processEvents()

    assert dialog._zoom == pytest.approx(1.25)
    assert bar_h.value() > 500 and bar_v.value() > 500  # thanh cuộn đi theo
    assert (bar_h.value() + pointer.x()) / dialog._zoom == pytest.approx(picture_x, abs=2)
    assert (bar_v.value() + pointer.y()) / dialog._zoom == pytest.approx(picture_y, abs=2)


def test_middle_button_drag_pans_the_other_way(dialog, qapp):
    bar_h, bar_v = _at_100_percent(dialog, qapp)
    middle = Qt.MouseButton.MiddleButton

    _mouse(dialog, QEvent.Type.MouseButtonPress, QPoint(200, 200), middle, middle)
    _mouse(dialog, QEvent.Type.MouseMove, QPoint(150, 120), Qt.MouseButton.NoButton, middle)
    _mouse(dialog, QEvent.Type.MouseButtonRelease, QPoint(150, 120), middle, Qt.MouseButton.NoButton)

    # kéo sang trái 50, lên trên 80 -> ảnh trôi theo tay, thanh cuộn tăng
    assert (bar_h.value(), bar_v.value()) == (550, 580)

    # thả rồi thì di chuột không kéo nữa
    _mouse(dialog, QEvent.Type.MouseMove, QPoint(0, 0), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton)
    assert (bar_h.value(), bar_v.value()) == (550, 580)


def test_left_button_drag_does_nothing(dialog, qapp):
    bar_h, bar_v = _at_100_percent(dialog, qapp)
    left = Qt.MouseButton.LeftButton

    _mouse(dialog, QEvent.Type.MouseButtonPress, QPoint(200, 200), left, left)
    _mouse(dialog, QEvent.Type.MouseMove, QPoint(150, 120), Qt.MouseButton.NoButton, left)
    _mouse(dialog, QEvent.Type.MouseButtonRelease, QPoint(150, 120), left, Qt.MouseButton.NoButton)

    assert (bar_h.value(), bar_v.value()) == (500, 500)
