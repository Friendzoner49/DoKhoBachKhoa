"""Put one finished dish (all its closed sizes, pre-ticked) back on sale with a
new deadline and portions."""
from PySide6.QtCore import QDate, Qt, QTime
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTimeEdit,
    QVBoxLayout,
)

from shop.core.pricing import PUBLIC_MARKUP_PCT, sale_unit_price

HEADERS = ["Món (bỏ tick nếu không mở)", "Cỡ", "Giá bán", "Hạn cũ", "Số suất đợt mới"]


def _price_text(dish: dict) -> str:
    if not dish["cost_price"] and not dish["fixed_price"]:
        return "chưa có giá"
    price = sale_unit_price(dish["cost_price"], PUBLIC_MARKUP_PCT, dish["fixed_price"])
    return f"{price:,.0f} ₽".replace(",", ".")


class ReopenDishesDialog(QDialog):
    def __init__(self, dishes: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mở bán lại món")
        self.resize(900, 380)
        self._dishes = dishes

        hint = QLabel(
            "Chọn hạn đặt mới và số suất. Giá giữ như cũ; muốn đổi giá, ảnh hay mô tả thì đóng cửa sổ này, "
            'sửa trong form mặt hàng và bấm "OK" trước.'
        )
        hint.setWordWrap(True)

        self.table = QTableWidget(len(dishes), len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self._spins: list[QSpinBox] = []
        for row, dish in enumerate(dishes):
            name = QTableWidgetItem(dish["option_group"] or dish["name"])
            name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            name.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(row, 0, name)
            y, m, d = dish["sale_until"].split("-")
            old = " ".join(filter(None, [dish["sale_until_time"], f"{d}/{m}/{y}"]))
            for col, value in enumerate([dish["option_label"] or "", _price_text(dish), old], start=1):
                self.table.setItem(row, col, QTableWidgetItem(value))
            spin = QSpinBox()
            spin.setRange(0, 100_000)
            spin.setSpecialValueText("— (không giới hạn)")
            spin.setValue(int(dish["stock_limit"] or 0))
            self._spins.append(spin)
            self.table.setCellWidget(row, 4, spin)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(4, 220)

        self.date_edit = QDateEdit(QDate.currentDate().addDays(4))
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd/MM/yyyy")
        self.time_edit = QTimeEdit(QTime(23, 59))
        self.time_edit.setDisplayFormat("HH:mm")
        self.time_edit.setMinimumWidth(110)
        deadline = QHBoxLayout()
        deadline.addWidget(QLabel("Hạn đặt mới:"))
        deadline.addWidget(self.date_edit)
        deadline.addWidget(QLabel("lúc"))
        deadline.addWidget(self.time_edit)
        deadline.addWidget(QLabel("(23:59 = hết ngày)"))
        deadline.addStretch()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Xem lại…")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        buttons.accepted.connect(self._review)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.table)
        layout.addLayout(deadline)
        layout.addWidget(buttons)

    def _checked_rows(self) -> list[int]:
        return [r for r in range(len(self._dishes)) if self.table.item(r, 0).checkState() == Qt.CheckState.Checked]

    def limits(self) -> dict[str, int | None]:
        return {self._dishes[r]["code"]: self._spins[r].value() or None for r in self._checked_rows()}

    def sale_until(self) -> str:
        return self.date_edit.date().toString("yyyy-MM-dd")

    def sale_until_time(self) -> str | None:
        clock = self.time_edit.time().toString("HH:mm")
        return None if clock == "23:59" else clock

    def _review(self):
        rows = self._checked_rows()
        if not rows:
            QMessageBox.information(self, "Chưa chọn món", "Tick ít nhất 1 món muốn mở bán lại.")
            return
        lines = []
        for r in rows:
            dish, limit = self._dishes[r], self._spins[r].value()
            size = f" ({dish['option_label']})" if dish["option_label"] else ""
            portions = f"{limit} suất" if limit else "không giới hạn suất"
            lines.append(f"• {dish['option_group'] or dish['name']}{size}: {_price_text(dish)}, {portions}")
        until = f"{self.time_edit.time().toString('HH:mm')} ngày {self.date_edit.date().toString('dd/MM/yyyy')}"
        answer = QMessageBox.question(
            self,
            "Mở bán lại?",
            "\n".join(lines) + f"\n\nNhận đặt đến {until}.\n\nMở bán lại các món này?",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.accept()
