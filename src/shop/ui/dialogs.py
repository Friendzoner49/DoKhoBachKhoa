"""Small input dialogs shared by the pages. Qt-only; talks to shop.core
through the connection each page already has, never imports sqlite
details itself beyond what core functions need."""
from pathlib import Path

from PySide6.QtCore import QDate, QSize, QTime, QTimer, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTabBar,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from shop.core.pricing import PUBLIC_MARKUP_PCT, effective_bulk_price, unit_price
from shop.core.products import gallery_list
from shop.core.text import normalize
from shop.paths import site_repo_dir
from shop.ui.rich_edit import RichTextBox

# Nhóm hàng chưa có mặt hàng nào vẫn phải hiện trong combo (lần 19,
# request #5) -- list_categories() chỉ trả nhóm ĐANG dùng, nên "Quà
# tặng" (vd Beluga vodka, lần 38) sẽ không tự xuất hiện nếu không liệt
# kê tay ở đây. Thêm nhóm mới vào đây khi cần chuẩn bị trước, không cần
# tạo sản phẩm giả.
_KNOWN_EMPTY_CATEGORIES = ["Quà tặng"]


def _ok_cancel(dialog, on_accept) -> QDialogButtonBox:
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(on_accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class _GalleryList(QListWidget):
    """Qt moves rows by drag in a list but does not scroll it meanwhile (tried
    with a real mouse), which strands photos that are off screen."""

    EDGE = 40  # px from either side where a drag scrolls the row
    STEP = 10  # px per tick

    def __init__(self):
        super().__init__()
        self._step = 0
        self._scroller = QTimer(self)
        self._scroller.setInterval(30)
        self._scroller.timeout.connect(self._scroll)

    def _scroll(self):
        if self.state() != QListWidget.State.DraggingState:  # dropped or cancelled
            self._scroller.stop()
            return
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() + self._step)

    def wheelEvent(self, event):
        """The wheel moves the row sideways; there is nothing to scroll up/down."""
        bar = self.horizontalScrollBar()
        if not bar.maximum():
            event.ignore()  # everything fits: let the form scroll
            return
        bar.setValue(bar.value() - event.angleDelta().y() - event.angleDelta().x())
        event.accept()

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)
        x = event.position().x()
        self._step = -self.STEP if x < self.EDGE else self.STEP if x > self.viewport().width() - self.EDGE else 0
        if not self._step:
            self._scroller.stop()
        elif not self._scroller.isActive():
            self._scroller.start()

    def dragLeaveEvent(self, event):
        self._scroller.stop()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._scroller.stop()
        super().dropEvent(event)


class ProductDialog(QDialog):
    """Add or edit a product. Pass `product` (a dict from shop.core.products)
    to edit; omit it to add a new one. `categories` is the list of
    distinct categories already in use (shop.core.products.list_categories),
    offered as an editable combo so the website's category grouping stays
    consistent instead of drifting into near-duplicate spellings."""

    def __init__(
        self,
        parent=None,
        product: dict | None = None,
        categories: list[str] | None = None,
        option_groups: list[str] | None = None,
        kitchens: list[tuple[str, str]] | None = None,
        reopenable: bool = False,
        kind: str | None = None,
        siblings: list[dict] | None = None,
    ):
        """kind "dish" / "grocery": opened from that section of the app -- the item type is
        fixed to it (the other radio is greyed out). `siblings`: every size of the dish
        being edited (cheapest first); they become the tabs of the form."""
        super().__init__(parent)
        self.setWindowTitle("Sửa mặt hàng" if product else "Thêm mặt hàng")
        self.editing = product is not None
        siblings = siblings or ([product] if product else [])

        self.code_edit = QLineEdit(product["code"] if product else "")
        self.code_edit.setEnabled(not self.editing)  # code is the primary key
        self.name_edit = QLineEdit(product["name"] if product else "")
        self.unit_edit = QLineEdit(product["unit"] if product else "")
        self.category_combo = QComboBox()
        self.category_combo.setEditable(True)
        self.category_combo.addItem("")  # blank = "Khác" on the website
        all_categories = list(categories or [])
        for extra in _KNOWN_EMPTY_CATEGORIES:
            if extra not in all_categories:
                all_categories.append(extra)
        self.category_combo.addItems(all_categories)
        if product and product.get("category"):
            if self.category_combo.findText(product["category"]) < 0:
                self.category_combo.addItem(product["category"])
            self.category_combo.setCurrentText(product["category"])
        self.cost_spin = QDoubleSpinBox()
        self.cost_spin.setRange(0, 10_000_000)
        self.cost_spin.setDecimals(6)  # some costs are per-kg fractions, e.g. 277.777...
        self.cost_spin.setSuffix(" RUB")
        self.cost_spin.setValue(product["cost_price"] if product else 0)
        self.bulk_qty_spin = QDoubleSpinBox()
        self.bulk_qty_spin.setRange(0, 100_000)
        self.bulk_qty_spin.setDecimals(2)
        self.bulk_qty_spin.setValue(product["bulk_qty"] if product else 0)
        # Tên đơn vị đóng gói lớn (lần 36) -- CHỈ để ghép thành dòng văn
        # bản gửi NCC ở "Cần nhập hàng gì?" (vd "thùng" cho mì 30 gói/thùng,
        # "túi" cho gạo 4,5kg/túi). KHÔNG dùng để tính giá -- bulk_qty vẫn
        # là con số duy nhất pricing.bulk_discount() dùng.
        self.bulk_unit_edit = QLineEdit(product.get("bulk_unit", "") if product else "")
        self.bulk_unit_edit.setPlaceholderText("vd: thùng, bao -- để trống = NCC bán lẻ, không làm tròn")
        self.bulk_unit_edit.setToolTip(
            "Có ghi (thùng, bao...): \"Cần nhập hàng gì?\" làm tròn LÊN đủ thùng/bao vì NCC chỉ bán nguyên kiện.\n"
            "Để trống: NCC bán lẻ -- đặt đúng số khách đặt; \"Số lượng sỉ\" khi đó chỉ để tính giá sỉ cho khách.\n"
            "Số lượng sỉ = 1: mặt hàng chỉ bán nguyên kiện (vd gạo bao 5kg) -- web hiện luôn giá sỉ."
        )
        # Tên tiếng Nga chính thức của mặt hàng (request 03/11/2026) -- để
        # đối chiếu với "Tên tiếng Nga (AI đọc)" của từng dòng hóa đơn NCC
        # khi hàng về. Mặc định rỗng, điền dần qua các đợt -- KHÔNG BAO GIỜ
        # xuất ra website (xem shop.tools.export_public.build_payload).
        self.name_ru_edit = QLineEdit(product.get("name_ru", "") if product else "")
        self.name_ru_edit.setPlaceholderText("Chỉ hiện trong app -- không bao giờ lên website")

        # Mô tả chi tiết (lần 38, "Quà tặng") -- chỉ dành cho mặt hàng
        # cần giới thiệu dài hơn 1 dòng tên (vd rượu quà tặng). Rỗng =
        # không hiện khối mô tả trên website/app, không ảnh hưởng 146
        # mặt hàng tạp hóa thường.
        self.description_box = RichTextBox(product.get("description", "") if product else "")
        self.description_edit = self.description_box.edit
        self.description_edit.setPlaceholderText(
            "Cho món ăn đặt trước, quà tặng... (khách bấm vào món mới thấy) -- để trống nếu không cần."
        )

        self.origin_box = RichTextBox(product.get("name_origin", "") if product else "")
        self.origin_edit = self.origin_box.edit
        self.origin_edit.setPlaceholderText(
            "Giải thích vì sao món có tên hoàng tộc này (khách bấm tab \"Nguồn gốc tên gọi\" mới thấy) -- để trống nếu chưa viết."
        )

        # One short line under the dish name on the web (e.g. its royal name).
        self.subtitle_edit = QLineEdit(product.get("subtitle", "") if product else "")
        self.subtitle_edit.setPlaceholderText("vd tên gọi hoàng tộc của món -- để trống nếu không cần")
        self.subtitle_edit.setToolTip("Một dòng chữ nhỏ ngay dưới tên món trên website, trước dòng đơn vị.")

        # Which kitchen cooks the dish; its link is what late customers are sent to when it is fully booked.
        self._kitchens = dict(kitchens or [])
        self.kitchen_combo = QComboBox()
        self.kitchen_combo.setEditable(True)
        self.kitchen_combo.addItem("")
        for name in self._kitchens:
            self.kitchen_combo.addItem(name)
        self.kitchen_combo.setCurrentText((product or {}).get("kitchen_name") or "")
        self.kitchen_combo.lineEdit().setPlaceholderText("vd: Cơm Nhà Toli -- gõ tên bếp mới hoặc chọn bếp đã có")
        self.kitchen_url_edit = QLineEdit((product or {}).get("kitchen_url") or "")
        self.kitchen_url_edit.setPlaceholderText("https://www.facebook.com/... -- link để khách liên hệ bếp")
        self.kitchen_combo.currentTextChanged.connect(self._kitchen_picked)

        # Own tab on the web, so a customer can spot what they don't eat.
        self.ingredients_box = RichTextBox(product.get("ingredients", "") if product else "")
        self.ingredients_edit = self.ingredients_box.edit
        self.ingredients_edit.setPlaceholderText(
            "Món đặt trước: mỗi thành phần 1 dòng (thịt lợn, hành phi, tiêu…) -- để trống nếu không cần."
        )

        # Image: a new file picked this session (self._picked_path, None
        # until the user chooses one -- the dialog only previews it, the
        # actual resize/save/manifest update happens after Ok, once the
        # caller knows the row exists -- see products_page.py) and a
        # "remove the current photo" flag, kept as two separate pieces of
        # state so "picked a new one" and "explicitly cleared it" can't
        # be confused with "didn't touch the image at all".
        self._picked_path: Path | None = None
        self._remove_image = False
        self._existing_image_filename = product.get("image_filename") if product else None

        self.image_preview = QLabel("Chưa có ảnh")
        self.image_preview.setFixedSize(168, 168)  # 140x140 * 1.2 (request #3, lần 19)
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_preview.setStyleSheet("border: 1px solid palette(mid);")
        if self._existing_image_filename:
            self._show_preview(site_repo_dir() / "images" / self._existing_image_filename)

        # Seasonal/limited-time products (lần 21, request: mặt hàng theo
        # mùa mở bán giới hạn 3-5 ngày) -- sale_until is managed via its
        # own setter (shop.core.products.set_sale_until), not through
        # upsert_product's values(), so there's no "None means keep"
        # ambiguity: whatever the item type + date show when Ok is pressed
        # IS the new state, every time.
        # Giá bán cố định cho món đặt trước (20/11/2026): chủ shop tự đặt giá
        # bán, mọi khách trả đúng giá này (không nhân markup riêng), kể cả "Dùng
        # nội bộ". Shop chỉ phân phối nên món không có giá vốn: lãi nhập tay trên
        # từng hóa đơn (29/11/2026).
        # Món nhiều cỡ (20/11/2026): các mã cùng "Tên món chung" hiện thành
        # 1 thẻ trên web, khách chọn cỡ. Mỗi cỡ vẫn là 1 mã riêng.
        self.option_group_combo = QComboBox()
        self.option_group_combo.setEditable(True)
        self.option_group_combo.addItem("")
        for g in option_groups or []:
            self.option_group_combo.addItem(g)
        self.option_group_combo.setCurrentText((product or {}).get("option_group") or "")
        self.option_group_combo.lineEdit().setPlaceholderText("vd: Bánh gối -- chỉ cần khi món có từ 2 cỡ")
        self.option_group_combo.setToolTip(
            "Tên của cả món, hiện trên web. Món có từ 2 cỡ thì cần gõ; món 1 cỡ để trống.\n"
            "Chú thích, mô tả, thành phần, hạn đặt và ảnh dùng chung cho mọi cỡ."
        )
        self.option_label_edit = QLineEdit((product or {}).get("option_label") or "")
        self.option_label_edit.setPlaceholderText("vd: Set 3 chiếc")
        self.fixed_price_spin = QSpinBox()
        self.fixed_price_spin.setRange(0, 10_000_000)
        self.fixed_price_spin.setSuffix(" RUB")
        self.fixed_price_spin.setSpecialValueText("— (chưa đặt giá)")
        self.fixed_price_spin.setValue(int(product["fixed_price"]) if product and product.get("fixed_price") else 0)
        self.fixed_price_spin.setToolTip(
            "Gõ giá bán của món (vd 350). Mọi khách trả đúng giá này, web hiện đúng giá này.\n"
            'Tiền lãi nhập sau, trên từng hóa đơn (nút "Nhập lãi phần món…").'
        )
        self.stock_limit_spin = QSpinBox()
        self.stock_limit_spin.setRange(0, 100_000)
        self.stock_limit_spin.setSuffix(" suất")
        self.stock_limit_spin.setSpecialValueText("— (không giới hạn)")
        self.stock_limit_spin.setValue(int((product or {}).get("stock_limit") or 0))
        self.stock_limit_spin.setToolTip(
            "Gõ TỔNG số suất mở bán đợt này (vd 8). Web hiện số còn lại, bot không nhận đơn vượt số đó.\n"
            "Đếm đơn online và hoá đơn gõ tay từ ngày bật. Mở lại món đã hết hạn = đợt mới, đếm lại.\n"
            'Sửa xong bấm "Cập nhật website giá".'
        )
        # The two kinds of item show different rows (27/11/2026); there is no
        # type column -- a dish is simply an item with an order deadline.
        self.dish_radio = QRadioButton("🍜 Món đặt trước")
        self.grocery_radio = QRadioButton("🛒 Đồ khô, tạp hoá")
        self.sale_until_edit = QDateEdit()
        self.sale_until_edit.setCalendarPopup(True)
        self.sale_until_edit.setDisplayFormat("yyyy-MM-dd")
        existing_sale_until = product.get("sale_until") if product else None
        if existing_sale_until:
            self.sale_until_edit.setDate(QDate.fromString(existing_sale_until, "yyyy-MM-dd"))
        else:
            self.sale_until_edit.setDate(QDate.currentDate().addDays(4))
        # Giờ chốt đơn (giờ của máy này). 23:59 = hết ngày, lưu là "không có giờ".
        self.sale_time_edit = QTimeEdit()
        self.sale_time_edit.setDisplayFormat("HH:mm")
        saved_time = (product or {}).get("sale_until_time") or "23:59"
        self.sale_time_edit.setTime(QTime.fromString(saved_time, "HH:mm"))
        self.sale_time_edit.setToolTip("Giờ ngừng nhận đặt trong ngày đó, theo giờ máy tính này. 23:59 = hết ngày.")
        seasonal_row = QHBoxLayout()
        seasonal_row.addWidget(self.sale_until_edit)
        seasonal_row.addWidget(QLabel("lúc"))
        seasonal_row.addWidget(self.sale_time_edit)
        seasonal_row.addStretch()

        pick_image_btn = QPushButton("Chọn ảnh từ máy…")
        pick_image_btn.clicked.connect(self._pick_image)
        remove_image_btn = QPushButton("Xóa ảnh")
        remove_image_btn.clicked.connect(self._on_remove_image)
        image_buttons = QVBoxLayout()
        image_buttons.addWidget(pick_image_btn)
        image_buttons.addWidget(remove_image_btn)
        image_buttons.addStretch()
        image_row = QHBoxLayout()
        image_row.addWidget(self.image_preview)
        image_row.addLayout(image_buttons)
        image_row.addStretch()

        # Bộ sưu tập ảnh (lần 38, "Quà tặng") -- NHIỀU ảnh/góc chụp cho 1
        # mặt hàng, khác với "Ảnh sản phẩm" phía trên (1 ảnh đại diện,
        # dùng cho thẻ sản phẩm/đăng kênh). Thêm/xóa chỉ thật sự ghi vào
        # images/ + products.gallery_filenames SAU khi mã hàng đã tồn tại
        # (giống hệt lý do image_row hoãn ghi -- xem _apply_dialog_image),
        # nên ở đây chỉ gom lại "sẽ thêm"/"sẽ xóa", caller áp dụng sau Ok.
        self._gallery_existing: list[str] = gallery_list(product) if product else []
        self._gallery_pending_add: list[Path] = []
        self._gallery_pending_remove: list[str] = []

        # One row that scrolls sideways, dragged to reorder. ListMode, not
        # IconMode: IconMode only moves the picture on screen, not the row.
        self.gallery_list_widget = _GalleryList()
        self.gallery_list_widget.setFlow(QListWidget.Flow.LeftToRight)
        self.gallery_list_widget.setWrapping(False)
        self.gallery_list_widget.setIconSize(QSize(72, 72))
        self.gallery_list_widget.setSpacing(2)
        self.gallery_list_widget.setFixedHeight(108)
        self.gallery_list_widget.setHorizontalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.gallery_list_widget.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.gallery_list_widget.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.gallery_list_widget.setToolTip("Giữ chuột trái và kéo ảnh sang trái/phải để đổi thứ tự.")
        self._refresh_gallery_widget()

        gallery_add_btn = QPushButton("Thêm ảnh vào bộ sưu tập…")
        gallery_add_btn.setToolTip("Chọn nhiều ảnh cùng lúc -- khách xem được hết các góc chụp khi bấm vào mặt hàng.")
        gallery_add_btn.clicked.connect(self._pick_gallery_images)
        gallery_remove_btn = QPushButton("Xóa ảnh đã chọn")
        gallery_remove_btn.clicked.connect(self._remove_selected_gallery_image)
        gallery_buttons = QHBoxLayout()
        gallery_buttons.addWidget(gallery_add_btn)
        gallery_buttons.addWidget(gallery_remove_btn)
        gallery_buttons.addStretch()

        # One dish, several sizes (13/12/2026): each size is a tab. ONE set of per-size
        # widgets (code, name, unit, price, size name, portions) is swapped in and out as
        # the tab changes; everything else in the form belongs to the whole dish.
        self.selling_check = QCheckBox("Đợt này có bán cỡ này")
        self.selling_check.setToolTip(
            "Bỏ tích = cỡ này nghỉ đợt này: không hiện trên web và bot, nhưng vẫn còn đây để tích lại lần sau."
        )
        self._sizes: list[dict] = [self._size_of(p) for p in siblings] or [self._blank_size()]
        self._removed: list[dict] = []
        self._current = 0
        if product:
            self._current = next((i for i, x in enumerate(self._sizes) if x["code"] == product["code"]), 0)
        self._loading = False
        self.size_bar = QTabBar()
        self.size_bar.setExpanding(False)
        self.size_bar.setTabsClosable(True)
        self.size_bar.setDrawBase(True)
        for x in self._sizes:
            self.size_bar.addTab(self._tab_title(x))
        self.size_bar.setCurrentIndex(self._current)
        self.size_bar.currentChanged.connect(self._on_size_tab_changed)
        self.size_bar.tabCloseRequested.connect(self._on_size_close)
        self.add_size_btn = QPushButton("➕ Thêm cỡ")
        self.add_size_btn.setAutoDefault(False)
        self.add_size_btn.setToolTip("Thêm một cỡ nữa cho món này (vd Set 5 chiếc). Mỗi cỡ có mã, giá và số suất riêng.")
        self.add_size_btn.clicked.connect(self._add_size)
        size_row = QHBoxLayout()
        size_row.addWidget(self.size_bar)
        size_row.addWidget(self.add_size_btn)
        size_row.addStretch()
        self._size_row_widget = QWidget()
        self._size_row_widget.setLayout(size_row)
        size_row.setContentsMargins(0, 0, 0, 0)
        self.option_label_edit.textChanged.connect(self._on_label_changed)
        self.selling_check.toggled.connect(self._on_name_changed)
        self.name_edit.textChanged.connect(self._on_name_changed)
        self.code_edit.textChanged.connect(self._on_name_changed)
        self._load_size()
        form = QFormLayout()
        form.addRow("Các cỡ của món:", self._size_row_widget)
        form.addRow("", self.selling_check)
        form.addRow("Mã hàng:", self.code_edit)
        form.addRow("Tên mặt hàng:", self.name_edit)
        form.addRow("Tên cỡ:", self.option_label_edit)
        form.addRow("Đơn vị:", self.unit_edit)
        form.addRow("Nhóm hàng (website):", self.category_combo)
        form.addRow("Giá bán (món đặt trước):", self.fixed_price_spin)
        form.addRow("Giá vốn:", self.cost_spin)
        form.addRow("Số lượng sỉ (0 = không có):", self.bulk_qty_spin)
        # Giá sỉ ngoại lệ: mặc định giá sỉ = công thức (giá bán × số lượng sỉ × 0,98).
        # Muốn giá khác cho riêng mặt hàng này thì tích "Thêm ngoại lệ" và gõ giá BÁN
        # cả bao/thùng (cố định, mọi khách như nhau, không nhân markup riêng).
        self.bulk_override_check = QCheckBox("Thêm ngoại lệ giá sỉ (giá bán cả bao/thùng)")
        self.bulk_override_check.setChecked(bool(product and product.get("bulk_price_override")))
        self.bulk_override_spin = QSpinBox()
        self.bulk_override_spin.setRange(1, 10_000_000)
        self.bulk_override_spin.setSuffix(" RUB / cả bao")
        self.bulk_override_spin.setValue(int(product["bulk_price_override"]) if product and product.get("bulk_price_override") else 1)
        self.bulk_override_hint = QLabel()
        self.bulk_override_hint.setWordWrap(True)
        for signal in (
            self.bulk_override_check.toggled,
            self.bulk_override_spin.valueChanged,
            self.bulk_qty_spin.valueChanged,
            self.cost_spin.valueChanged,
        ):
            signal.connect(self._refresh_bulk_override)
        self.bulk_override_check.toggled.connect(self._prefill_bulk_override)
        form.addRow("", self.bulk_override_check)
        form.addRow("Giá sỉ ngoại lệ:", self.bulk_override_spin)
        form.addRow("", self.bulk_override_hint)
        self._refresh_bulk_override()
        form.addRow("Tên đơn vị đóng gói lớn:", self.bulk_unit_edit)
        form.addRow("Tên tiếng Nga:", self.name_ru_edit)
        form.addRow("Số suất có hạn:", self.stock_limit_spin)
        # Everything below belongs to the whole dish, not to the size tab above.
        self.shared_title = QLabel("<b>Chung cho cả món (mọi cỡ)</b>")
        form.addRow(self.shared_title)
        form.addRow("Tên món chung:", self.option_group_combo)
        form.addRow("Chú thích dưới tên:", self.subtitle_edit)
        form.addRow("Bếp nấu món:", self.kitchen_combo)
        form.addRow("Link liên hệ bếp:", self.kitchen_url_edit)
        form.addRow("Hạn đặt:", seasonal_row)
        # Tabbed, not two rows: a second row pushed the dialog off a 1080p screen.
        text_tabs = QTabWidget()
        text_tabs.addTab(self.description_box, "Mô tả chi tiết")
        text_tabs.addTab(self.ingredients_box, "Thành phần")
        text_tabs.addTab(self.origin_box, "Nguồn gốc tên gọi")
        # Was 96 px; two more text lines of room, plus the row of format buttons (13/12/2026).
        text_tabs.setFixedHeight(96 + 2 * self.fontMetrics().lineSpacing() + 28)
        form.addRow("Giới thiệu món:", text_tabs)
        self._form, self._text_tabs, self._sale_row = form, text_tabs, seasonal_row
        form.addRow("Ảnh sản phẩm:", image_row)
        form.addRow("Bộ sưu tập ảnh:", self.gallery_list_widget)
        form.addRow("", gallery_buttons)
        form.addRow("", QLabel("Kéo ảnh để đổi thứ tự trên web. Nhiều ảnh: giữ ảnh sát mép khung để tự cuộn."))

        buttons = _ok_cancel(self, self.accept)

        type_row = QHBoxLayout()
        type_row.addWidget(QLabel("Loại hàng:"))
        type_row.addWidget(self.dish_radio)
        type_row.addWidget(self.grocery_radio)
        type_row.addStretch()
        # Past-deadline dish only: leaves this form (nothing typed here is saved)
        # and opens "Mở bán lại món" for all its sizes.
        self.reopen_requested = False
        if reopenable:
            reopen_btn = QPushButton("🔁 Mở bán lại món…")
            reopen_btn.setToolTip(
                "Đặt hạn mới và số suất, rồi cập nhật web và đăng kênh.\n"
                'Chỗ đang sửa dở ở form này sẽ KHÔNG được lưu: muốn đổi giá hay ảnh thì bấm "OK" trước.'
            )
            reopen_btn.setAutoDefault(False)
            reopen_btn.clicked.connect(self._request_reopen)
            type_row.addWidget(reopen_btn)
        # The rows scroll, so the type choice and OK/Cancel stay on screen even
        # on a small or Windows-scaled display.
        self._body = QWidget()
        self._body.setLayout(form)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self._body)

        layout = QVBoxLayout(self)
        layout.addLayout(type_row)
        layout.addWidget(scroll)
        layout.addWidget(buttons)

        # New items default to a dish (the owner's weekly job). Connected last:
        # the handler needs every row to exist.
        is_dish = product is None or bool(existing_sale_until)
        if kind:
            is_dish = kind == "dish"
            (self.grocery_radio if is_dish else self.dish_radio).setEnabled(False)
        (self.dish_radio if is_dish else self.grocery_radio).setChecked(True)
        self.dish_radio.toggled.connect(self._apply_item_type)
        self._apply_item_type()

    def _show_preview(self, path: Path) -> None:
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return
        self.image_preview.setPixmap(
            pixmap.scaled(168, 168, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        )

    def _pick_image(self) -> None:
        from shop.core.product_images import MIN_SHORT_SIDE

        path_str, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh sản phẩm", "", "Ảnh (*.jpg *.jpeg *.png *.webp)")
        if not path_str:
            return
        pixmap = QPixmap(path_str)
        if pixmap.isNull():
            QMessageBox.warning(self, "Ảnh không hợp lệ", "Không đọc được file này -- thử chọn file ảnh khác.")
            return
        if min(pixmap.width(), pixmap.height()) < MIN_SHORT_SIDE:
            QMessageBox.warning(
                self,
                "Ảnh quá nhỏ",
                f"Ảnh {pixmap.width()}x{pixmap.height()}px -- cạnh ngắn cần tối thiểu {MIN_SHORT_SIDE}px để hiển thị rõ trên website.",
            )
            return
        self._picked_path = Path(path_str)
        self._remove_image = False
        self._show_preview(self._picked_path)

    def _on_remove_image(self) -> None:
        self._picked_path = None
        self._remove_image = True
        self.image_preview.setPixmap(QPixmap())
        self.image_preview.setText("Chưa có ảnh")

    def gallery_order(self) -> list[tuple[str, str | Path]]:
        """The gallery as the owner arranged it: ("existing", filename) or
        ("new", local path), in the order of the row after any dragging."""
        rows = []
        for i in range(self.gallery_list_widget.count()):
            kind, value = self.gallery_list_widget.item(i).data(Qt.ItemDataRole.UserRole)
            rows.append((kind, Path(value) if kind == "new" else value))
        return rows

    def _refresh_gallery_widget(self) -> None:
        wanted = [("existing", f) for f in self._gallery_existing if f not in self._gallery_pending_remove]
        wanted += [("new", p) for p in self._gallery_pending_add]
        # Keep the dragged order; photos not in the row yet go to the end.
        ordered = [entry for entry in self.gallery_order() if entry in wanted]
        ordered += [entry for entry in wanted if entry not in ordered]
        self.gallery_list_widget.clear()
        images_dir = site_repo_dir() / "images"
        for kind, value in ordered:
            if kind == "existing":
                item = QListWidgetItem(QIcon(str(images_dir / value)), "")
                item.setToolTip(f"{value} -- kéo để đổi thứ tự")
            else:
                item = QListWidgetItem(QIcon(str(value)), "(mới)")
                item.setToolTip(f"{value.name} -- sẽ lưu khi bấm OK")
            item.setData(Qt.ItemDataRole.UserRole, (kind, str(value)))
            self.gallery_list_widget.addItem(item)

    def _pick_gallery_images(self) -> None:
        from shop.core.product_images import MIN_SHORT_SIDE

        paths, _ = QFileDialog.getOpenFileNames(self, "Thêm ảnh vào bộ sưu tập", "", "Ảnh (*.jpg *.jpeg *.png *.webp)")
        if not paths:
            return
        rejected = []
        for path_str in paths:
            pixmap = QPixmap(path_str)
            if pixmap.isNull() or min(pixmap.width(), pixmap.height()) < MIN_SHORT_SIDE:
                rejected.append(Path(path_str).name)
                continue
            if Path(path_str) not in self._gallery_pending_add:
                self._gallery_pending_add.append(Path(path_str))
        self._refresh_gallery_widget()
        if rejected:
            QMessageBox.warning(
                self,
                "Một số ảnh không hợp lệ",
                "Bỏ qua (ảnh hỏng hoặc quá nhỏ, cạnh ngắn cần tối thiểu "
                f"{MIN_SHORT_SIDE}px):\n" + "\n".join(rejected),
            )

    def _remove_selected_gallery_image(self) -> None:
        item = self.gallery_list_widget.currentItem()
        if item is None:
            return
        kind, value = item.data(Qt.ItemDataRole.UserRole)
        if kind == "existing":
            self._gallery_pending_remove.append(value)
        else:
            self._gallery_pending_add.remove(Path(value))
        self._refresh_gallery_widget()

    # ---- size tabs ----
    @staticmethod
    def _size_of(p: dict) -> dict:
        return {"code": p["code"], "name": p["name"], "unit": p.get("unit") or "", "label": p.get("option_label") or "",
                "price": int(p["fixed_price"]) if p.get("fixed_price") else 0,
                "limit": int(p.get("stock_limit") or 0), "new": False, "auto": None,
                "selling": bool(p.get("active", True))}

    @staticmethod
    def _blank_size() -> dict:
        return {"code": "", "name": "", "unit": "", "label": "", "price": 0, "limit": 0, "new": True, "auto": None, "selling": True}

    @staticmethod
    def _tab_title(x: dict) -> str:
        title = x["label"] or x["name"] or x["code"] or "Cỡ mới"
        return title if x.get("selling", True) else f"{title} (nghỉ)"

    def _store_size(self) -> None:
        """Widgets -> the current size's record."""
        if self._loading or not (0 <= self._current < len(self._sizes)):
            return
        x = self._sizes[self._current]
        x.update(code=self.code_edit.text().strip(), name=self.name_edit.text().strip(),
                 unit=self.unit_edit.text().strip(), label=self.option_label_edit.text().strip(),
                 price=self.fixed_price_spin.value(), limit=self.stock_limit_spin.value(),
                 selling=self.selling_check.isChecked())

    def _load_size(self) -> None:
        """The current size's record -> widgets."""
        x = self._sizes[self._current]
        self._loading = True
        self.code_edit.setText(x["code"])
        self.code_edit.setEnabled(x["new"])  # a saved code is the primary key
        self.name_edit.setText(x["name"])
        self.unit_edit.setText(x["unit"])
        self.option_label_edit.setText(x["label"])
        self.fixed_price_spin.setValue(x["price"])
        self.stock_limit_spin.setValue(x["limit"])
        self.selling_check.setChecked(x["selling"])
        self._loading = False

    def _on_size_tab_changed(self, index: int) -> None:
        if self._loading or index < 0 or index >= len(self._sizes):
            return
        self._store_size()
        self._current = index
        self._load_size()

    def _refresh_tab_title(self) -> None:
        self.size_bar.setTabText(self._current, self._tab_title(self._sizes[self._current]))

    def _on_label_changed(self, _text: str) -> None:
        if self._loading:
            return
        self._store_size()
        x = self._sizes[self._current]
        group = self.option_group_combo.currentText().strip()
        # A new size names itself "<món> - <cỡ>" until the owner types a name of their own.
        if x["new"] and x["label"] and self.name_edit.text().strip() in ("", x["auto"] or ""):
            x["auto"] = f"{group} - {x['label']}" if group else x["label"]
            self._loading = True
            self.name_edit.setText(x["auto"])
            self._loading = False
            x["name"] = x["auto"]
        self._refresh_tab_title()

    def _on_name_changed(self, _text: str) -> None:
        if self._loading:
            return
        self._store_size()
        self._refresh_tab_title()

    def _add_size(self) -> None:
        self._store_size()
        # The first extra size turns a single dish into a multi-size one: it needs a dish name.
        if not self.option_group_combo.currentText().strip():
            self.option_group_combo.setCurrentText(self._sizes[0]["name"])
        fresh = self._blank_size()
        fresh["unit"] = self._sizes[self._current]["unit"]
        self._sizes.append(fresh)
        self._loading = True
        self.size_bar.addTab(self._tab_title(fresh))
        self._loading = False
        self._current = len(self._sizes) - 1
        self._loading = True
        self.size_bar.setCurrentIndex(self._current)
        self._loading = False
        self._load_size()
        self.option_label_edit.setFocus()

    def _on_size_close(self, index: int) -> None:
        if len(self._sizes) <= 1:
            QMessageBox.information(
                self, "Cần ít nhất một cỡ",
                'Món phải còn ít nhất 1 cỡ. Muốn ngừng bán cả món, chọn "Ngừng bán" ở ô trạng thái ngoài danh sách.',
            )
            return
        self._store_size()
        x = self._sizes[index]
        title = self._tab_title(x)
        if not x["new"]:
            ok = QMessageBox.question(
                self, "Cho cỡ nghỉ",
                f'Cho cỡ "{title}" nghỉ? Cỡ này sẽ ngừng bán và biến khỏi web sau khi bấm OK; hóa đơn cũ vẫn giữ nguyên. '
                'Muốn bán lại: mở món, chọn cỡ đó và tích "Đợt này có bán cỡ này".',
            )
            if ok != QMessageBox.StandardButton.Yes:
                return
            self._removed.append(x)
        self._sizes.pop(index)
        if index < self._current:
            self._current -= 1
        self._current = max(0, min(self._current, len(self._sizes) - 1))
        self._loading = True
        self.size_bar.removeTab(index)
        self.size_bar.setCurrentIndex(self._current)
        self._loading = False
        self._load_size()

    def size_results(self) -> list[dict]:
        """Every size kept in the form (tab order), with its own code/name/unit/size name/price/portions."""
        self._store_size()
        return [dict(x) for x in self._sizes]

    def removed_codes(self) -> list[str]:
        """Saved sizes whose tab was closed: to be set to "ngừng bán" by the caller."""
        return [x["code"] for x in self._removed]

    def _request_reopen(self) -> None:
        self.reopen_requested = True
        self.reject()

    def is_dish(self) -> bool:
        return self.dish_radio.isChecked()

    def _apply_item_type(self, *_args) -> None:
        """Show only the chosen kind's rows. Hidden grocery fields keep their
        values; dish values are returned as None/'' for a grocery item."""
        dish = self.is_dish()
        for field in (self.fixed_price_spin, self._sale_row, self.stock_limit_spin, self.subtitle_edit,
                      self.kitchen_combo, self.kitchen_url_edit,
                      self.option_group_combo, self.option_label_edit, self.selling_check):
            self._form.setRowVisible(field, dish)
        self._form.setRowVisible(self._size_row_widget, dish)
        self._form.setRowVisible(self.shared_title, dish)
        for field in (self.cost_spin, self.category_combo, self.bulk_qty_spin, self.bulk_override_check, self.bulk_override_spin,
                      self.bulk_override_hint, self.bulk_unit_edit, self.name_ru_edit):
            self._form.setRowVisible(field, not dish)
        self._text_tabs.setTabVisible(1, dish)
        self._text_tabs.setTabVisible(2, dish)
        self._fit_to_screen()

    def _fit_to_screen(self) -> None:
        """As tall as the visible rows need, but never taller than the screen."""
        self._form.activate()
        body = self._body.sizeHint()
        chrome = 100  # type row + OK/Cancel + margins
        available = self.screen().availableGeometry().height() - 40  # title bar
        self.resize(body.width() + 40, min(body.height() + chrome, available))
        if self.isVisible():
            top = self.screen().availableGeometry().top()
            self.move(self.x(), max(top, min(self.y(), top + available - self.height())))

    def option_value(self) -> tuple[str | None, str | None]:
        """(group, label) of a multi-size dish; (None, None) unless "Món ăn đặt
        trước" and a group name is typed."""
        group = self.option_group_combo.currentText().strip()
        if not self.is_dish() or not group:
            return None, None
        return group, self.option_label_edit.text().strip() or None

    def fixed_price_value(self) -> int | None:
        """The dish's fixed sale price, or None (= price from cost x markup).
        Only for a "Món đặt trước", so switching to grocery clears the
        price and a grocery item never carries a hidden fixed price."""
        if not self.is_dish() or self.fixed_price_spin.value() <= 0:
            return None
        return self.fixed_price_spin.value()

    def stock_limit_value(self) -> int | None:
        """Portions on sale this round, or None (no limit / not a dish)."""
        if not self.is_dish() or self.stock_limit_spin.value() <= 0:
            return None
        return self.stock_limit_spin.value()

    def sale_until_value(self) -> str | None:
        if not self.is_dish():
            return None
        return self.sale_until_edit.date().toString("yyyy-MM-dd")

    def sale_until_time_value(self) -> str | None:
        """"HH:MM", or None for end of day / not a dish."""
        clock = self.sale_time_edit.time().toString("HH:mm")
        if not self.is_dish() or clock == "23:59":
            return None
        return clock

    def picked_image_path(self) -> Path | None:
        """A new local file chosen this session, to be validated/resized/
        saved by shop.ui.local_image.apply_local_image after the product
        row itself is saved. None if the user didn't pick a new photo."""
        return self._picked_path

    def image_removed(self) -> bool:
        """True only if the user explicitly clicked "Xóa ảnh" -- distinct
        from simply not touching the image this time."""
        return self._remove_image

    def description_value(self) -> str:
        return self.description_edit.markup()

    def name_origin_value(self) -> str:
        return self.origin_edit.markup() if self.is_dish() else ""

    def subtitle_value(self) -> str:
        return self.subtitle_edit.text().strip() if self.is_dish() else ""

    def _kitchen_picked(self, name: str) -> None:
        """Choosing a known kitchen fills in its link (the owner can still change it)."""
        known = self._kitchens.get(name.strip())
        if known:
            self.kitchen_url_edit.setText(known)

    def kitchen_value(self) -> tuple[str, str]:
        if not self.is_dish():
            return "", ""
        return self.kitchen_combo.currentText().strip(), self.kitchen_url_edit.text().strip()

    def kitchen_error(self) -> str:
        """Plain Vietnamese reason the kitchen fields can't be saved, '' when fine."""
        name, url = self.kitchen_value()
        if url and not url.lower().startswith(("http://", "https://")):
            return "Link liên hệ bếp phải bắt đầu bằng http:// hoặc https:// (vd https://www.facebook.com/tenbep)."
        if url and not name:
            return "Đã có link liên hệ thì cần ghi cả tên bếp."
        return ""

    def ingredients_value(self) -> str:
        return self.ingredients_edit.markup() if self.is_dish() else ""

    def gallery_additions(self) -> list[Path]:
        """Local files picked this session, not yet resized/saved --
        applied by the caller (shop.ui.products_page) after the product
        row exists, same reasoning as picked_image_path()."""
        return list(self._gallery_pending_add)

    def _refresh_bulk_override(self, *_args):
        bulk_qty = self.bulk_qty_spin.value()
        usable = bulk_qty > 0
        self.bulk_override_check.setEnabled(usable)
        self.bulk_override_spin.setEnabled(usable and self.bulk_override_check.isChecked())
        if not usable:
            self.bulk_override_hint.setText("Cần nhập Số lượng sỉ trước thì mới đặt được giá sỉ riêng.")
            return
        price = unit_price(self.cost_spin.value(), PUBLIC_MARKUP_PCT)
        formula = effective_bulk_price(price, bulk_qty)
        text = f"Theo công thức (giá web {PUBLIC_MARKUP_PCT}%): {formula:,} RUB cả bao/thùng.".replace(",", ".")
        if self.bulk_override_check.isChecked():
            cost_total = self.cost_spin.value() * bulk_qty
            if self.bulk_override_spin.value() < cost_total:
                text += f" ⚠ Giá ngoại lệ đang THẤP HƠN giá vốn cả bao ({cost_total:,.0f} RUB) — bán lỗ.".replace(",", ".")
            if self.bulk_override_spin.value() > price * bulk_qty:
                text += " Lưu ý: cao hơn giá lẻ × số lượng nên thực tế vẫn tính theo giá lẻ."
        self.bulk_override_hint.setText(text)

    def _prefill_bulk_override(self, checked: bool):
        """Ticking "Thêm ngoại lệ" starts from the formula's price, never from a
        meaningless 1 RUB that one stray OK click could save."""
        if checked and self.bulk_qty_spin.value() > 0 and self.bulk_override_spin.value() <= 1:
            price = unit_price(self.cost_spin.value(), PUBLIC_MARKUP_PCT)
            self.bulk_override_spin.setValue(max(1, effective_bulk_price(price, self.bulk_qty_spin.value())))

    def _check_sizes(self) -> bool:
        """Dish only: every size needs a code, name and price; with 2+ sizes also a dish
        name and a distinct size name each. Shows the first problem and returns False."""
        sizes = self.size_results()
        group = self.option_group_combo.currentText().strip()
        if len(sizes) > 1 and not group:
            QMessageBox.warning(self, "Chưa có tên món chung", 'Món có từ 2 cỡ: gõ "Tên món chung" (vd Bánh gối).')
            return False
        if not any(x["selling"] for x in sizes):
            QMessageBox.warning(
                self, "Không có cỡ nào để bán",
                'Phải còn ít nhất 1 cỡ "Đợt này có bán". Muốn ngừng cả món, chọn "Ngừng bán" ở ô trạng thái ngoài danh sách.',
            )
            return False
        seen_codes, seen_labels = set(), set()
        for i, x in enumerate(sizes):
            where = f'Cỡ "{self._tab_title(x)}" (tab {i + 1}): '
            problem = None
            if not x["code"] or not x["name"]:
                problem = "cần nhập mã hàng và tên mặt hàng."
            elif x["code"] in seen_codes:
                problem = f'mã "{x["code"]}" trùng với cỡ khác của món.'
            elif x["price"] <= 0:
                problem = 'chưa có giá: gõ giá vào ô "Giá bán (món đặt trước)" (vd 350), nếu không web sẽ hiện 0 RUB.'
            elif len(sizes) > 1 and not x["label"]:
                problem = 'gõ "Tên cỡ" để khách phân biệt (vd "Set 3 chiếc").'
            elif len(sizes) > 1 and x["label"].casefold() in seen_labels:
                problem = f'tên cỡ "{x["label"]}" trùng với cỡ khác.'
            if problem:
                self.size_bar.setCurrentIndex(i)
                QMessageBox.warning(self, "Chưa đủ thông tin", where + problem)
                return False
            seen_codes.add(x["code"])
            seen_labels.add(x["label"].casefold())
        return True

    def accept(self):
        if self.is_dish() and not self._check_sizes():
            return
        if self.is_dish() and self.kitchen_error():
            QMessageBox.warning(self, "Bếp nấu món", self.kitchen_error())
            return
        value = self.bulk_override_value()
        cost_total = self.cost_spin.value() * self.bulk_qty_spin.value()
        if not self.is_dish() and value is not None and value < cost_total:
            message = (
                f"Giá sỉ ngoại lệ {value:,} RUB thấp hơn giá vốn cả bao/thùng ({cost_total:,.0f} RUB) — bán lỗ.\n\n"
                "Vẫn lưu?"
            ).replace(",", ".")
            answer = QMessageBox.question(self, "Giá sỉ thấp hơn giá vốn", message)
            if answer != QMessageBox.StandardButton.Yes:
                return
        super().accept()

    def bulk_override_value(self) -> int | None:
        """The fixed whole-bag sale price the owner typed, or None (= use the formula)."""
        if self.bulk_qty_spin.value() > 0 and self.bulk_override_check.isChecked():
            return self.bulk_override_spin.value()
        return None

    def gallery_removals(self) -> list[str]:
        """Existing gallery filenames marked for removal this session."""
        return list(self._gallery_pending_remove)

    def values(self) -> dict:
        return {
            "code": self.code_edit.text().strip(),
            "name": self.name_edit.text().strip(),
            "unit": self.unit_edit.text().strip() or None,
            "category": self.category_combo.currentText().strip() or None,
            "cost_price": self.cost_spin.value(),
            "bulk_qty": self.bulk_qty_spin.value(),
            "bulk_unit": self.bulk_unit_edit.text().strip(),
            "name_ru": self.name_ru_edit.text().strip(),
        }


class HideExpiredDishesDialog(QDialog):
    """Pick which past-deadline dishes to hide from the website now
    (14/11/2026). Hiding = "Ngừng bán" (active=0): nothing is deleted and
    the dish can be brought back next time it's cooked. Dishes left
    unticked stay on the web, greyed "Hết hạn đặt", until the site's own
    7-day cut-off (FOOD_EXPIRED_VISIBLE_DAYS in the site template)."""

    def __init__(self, dishes: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ẩn món hết hạn đặt")
        self.setMinimumWidth(460)

        hint = QLabel(
            "Tick món muốn ẩn khỏi website. Món không tick vẫn hiện trên web (màu xám, "
            '"Hết hạn đặt") và tự ẩn sau 7 ngày.\n'
            'Muốn bán lại món đã ẩn: tích "Hiện cả mặt hàng đã ẩn/ngừng bán", bấm đúp vào món, '
            'rồi bấm "🔁 Mở bán lại món…".'
        )
        hint.setWordWrap(True)

        self.list = QListWidget()
        for dish in dishes:
            y, m, d = dish["sale_until"].split("-")
            clock = f"{dish['sale_until_time']} " if dish.get("sale_until_time") else ""
            item = QListWidgetItem(f"{dish['name']}  —  hết hạn đặt {clock}{d}/{m}/{y}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, dish["code"])
            self.list.addItem(item)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Ẩn các món đã tick")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.list)
        layout.addWidget(buttons)

    def checked_codes(self) -> list[str]:
        return [
            self.list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.list.count())
            if self.list.item(i).checkState() == Qt.CheckState.Checked
        ]


class CustomerDialog(QDialog):
    def __init__(self, parent=None, customer: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Sửa khách hàng" if customer else "Thêm khách hàng")

        self.name_edit = QLineEdit(customer["name"] if customer else "")
        self.address_edit = QLineEdit(customer.get("address") or "" if customer else "")
        self.contact_edit = QLineEdit(customer.get("contact") or "" if customer else "")
        self.markup_spin = QDoubleSpinBox()
        self.markup_spin.setRange(-100, 1000)
        self.markup_spin.setDecimals(2)
        self.markup_spin.setSuffix(" %")
        self.markup_spin.setValue(customer["default_markup_pct"] if customer else 7)
        self.opening_balance_spin = QDoubleSpinBox()
        self.opening_balance_spin.setRange(-100_000_000, 100_000_000)
        self.opening_balance_spin.setDecimals(0)
        self.opening_balance_spin.setSuffix(" RUB")
        self.opening_balance_spin.setValue(customer["opening_balance"] if customer else 0)

        form = QFormLayout()
        form.addRow("Tên khách hàng:", self.name_edit)
        form.addRow("Địa chỉ:", self.address_edit)
        form.addRow("Liên hệ (SĐT/Telegram):", self.contact_edit)
        form.addRow("% markup mặc định:", self.markup_spin)
        self.internal_check = QCheckBox("Dùng nội bộ (chính tôi): đồ khô giá gốc, không tính công nợ/lợi nhuận")
        self.internal_check.setToolTip("Món đặt trước không có giá gốc nên tính đúng giá bán của món.")
        self.internal_check.setChecked(bool(customer and customer.get("internal")))
        self.internal_check.toggled.connect(self._on_internal_toggled)
        form.addRow("", self.internal_check)
        self._on_internal_toggled(self.internal_check.isChecked())
        form.addRow("Công nợ đầu kỳ:", self.opening_balance_spin)

        buttons = _ok_cancel(self, self.accept)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _on_internal_toggled(self, checked: bool):
        # Internal use = cost price: markup 0 flows into every invoice
        # (invoice editor, online-order conversion) with no other change.
        if checked:
            self.markup_spin.setValue(0)
        self.markup_spin.setEnabled(not checked)

    def values(self) -> dict:
        return {
            "internal": int(self.internal_check.isChecked()),
            "name": self.name_edit.text().strip(),
            "address": self.address_edit.text().strip() or None,
            "contact": self.contact_edit.text().strip() or None,
            "default_markup_pct": self.markup_spin.value(),
            "opening_balance": int(self.opening_balance_spin.value()),
        }


class PaymentDialog(QDialog):
    def __init__(self, parent=None, unpaid: list[dict] | None = None, debt: int | None = None):
        """`unpaid` = shop.core.summary.unpaid_invoices(): tick the invoices the customer
        is paying and the amount fills itself in (no odd numbers to type)."""
        super().__init__(parent)
        self.setWindowTitle("Ghi nhận thanh toán")
        self._unpaid = unpaid or []
        self._debt = debt

        self.amount_spin = QDoubleSpinBox()
        self.amount_spin.setRange(0, 100_000_000)
        self.amount_spin.setDecimals(0)
        self.amount_spin.setSuffix(" RUB")
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.note_edit = QLineEdit()

        form = QFormLayout()
        form.addRow("Số tiền:", self.amount_spin)
        form.addRow("Ngày:", self.date_edit)
        form.addRow("Ghi chú:", self.note_edit)

        buttons = _ok_cancel(self, self.accept)

        layout = QVBoxLayout(self)
        if self._unpaid:
            layout.addWidget(QLabel("Khách trả cho hóa đơn nào? Tích chọn — số tiền tự điền.\nKhông tích thì tiền trừ vào nợ cũ nhất."))
            self.invoice_list = QListWidget()
            for u in self._unpaid:
                text = f"#{u['id']} · {u['invoice_date']} · còn {u['remaining']:,} ₽".replace(",", ".")
                if u["remaining"] != u["total"]:
                    text += f" (hóa đơn {u['total']:,} ₽, đã trả một phần)".replace(",", ".")
                item = QListWidgetItem(text)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setData(Qt.ItemDataRole.UserRole, (u["id"], u["remaining"]))
                self.invoice_list.addItem(item)
            self.invoice_list.itemChanged.connect(self._on_invoice_ticked)
            layout.addWidget(self.invoice_list)
        if self._debt:
            pay_all_btn = QPushButton(f"Trả hết công nợ ({self._debt:,} ₽)".replace(",", "."))
            pay_all_btn.clicked.connect(lambda: self.amount_spin.setValue(self._debt))
            layout.addWidget(pay_all_btn)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _ticked(self) -> list[tuple[int, int]]:
        """(invoice id, remaining) of every ticked invoice."""
        if not self._unpaid:
            return []
        return [
            item.data(Qt.ItemDataRole.UserRole)
            for item in (self.invoice_list.item(i) for i in range(self.invoice_list.count()))
            if item.checkState() == Qt.CheckState.Checked
        ]

    def _on_invoice_ticked(self, _item):
        ticked = self._ticked()
        self.amount_spin.setValue(sum(remaining for _id, remaining in ticked))
        if ticked:
            self.note_edit.setText("Thanh toán hóa đơn " + ", ".join(f"#{invoice_id}" for invoice_id, _r in ticked))
        elif self.note_edit.text().startswith("Thanh toán hóa đơn "):
            self.note_edit.clear()

    def values(self) -> dict:
        return {
            "amount": int(self.amount_spin.value()),
            "paid_at": self.date_edit.date().toString("yyyy-MM-dd"),
            "note": self.note_edit.text().strip() or None,
            "invoice_ids": [invoice_id for invoice_id, _remaining in self._ticked()],
        }


class PaymentsListDialog(QDialog):
    """View and delete a customer's recorded payments."""

    def __init__(self, parent, conn, customer_id: int, customer_name: str):
        super().__init__(parent)
        self.conn = conn
        self.customer_id = customer_id
        self.setWindowTitle(f"Lịch sử thanh toán — {customer_name}")
        self.resize(504, 480)  # 420x400 * 1.2 (request #3, lần 19)

        self.list_widget = QListWidget()
        delete_btn = QPushButton("Xóa khoản thanh toán đã chọn")
        delete_btn.clicked.connect(self._delete_selected)
        close_btn = QPushButton("Đóng")
        close_btn.clicked.connect(self.accept)

        buttons = QHBoxLayout()
        buttons.addWidget(delete_btn)
        buttons.addStretch()
        buttons.addWidget(close_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(self.list_widget)
        layout.addLayout(buttons)

        self.refresh()

    def refresh(self):
        from shop.core.payments import list_payments

        self.list_widget.clear()
        self._payments = list_payments(self.conn, self.customer_id)
        for p in self._payments:
            text = f"{p['paid_at']}  —  {p['amount']:,} RUB".replace(",", ".")
            if p["note"]:
                text += f"  ({p['note']})"
            item = QListWidgetItem(text)
            item.setData(256, p["id"])
            self.list_widget.addItem(item)

    def _delete_selected(self):
        from shop.core.payments import delete_payment

        item = self.list_widget.currentItem()
        if item is None:
            return
        confirm = QMessageBox.question(self, "Xóa thanh toán", "Xóa khoản thanh toán này? Công nợ sẽ tăng lại tương ứng.")
        if confirm == QMessageBox.StandardButton.Yes:
            delete_payment(self.conn, item.data(256))
            self.refresh()


class ProductPickerDialog(QDialog):
    """Search-and-pick a product by name or code, for adding an invoice line."""

    def __init__(self, parent, products: list[dict]):
        super().__init__(parent)
        self.setWindowTitle("Chọn mặt hàng")
        self.resize(504, 576)  # 420x480 * 1.2 (request #3, lần 19)
        self._products = products
        self.selected_code: str | None = None

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Gõ để tìm theo tên hoặc mã...")
        self.search_edit.textChanged.connect(self._refilter)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(self._pick)

        buttons = _ok_cancel(self, self._confirm)

        layout = QVBoxLayout(self)
        layout.addWidget(self.search_edit)
        layout.addWidget(self.list_widget)
        layout.addWidget(buttons)

        self._refilter("")

    def _refilter(self, text: str):
        text = normalize(text)
        self.list_widget.clear()
        for p in self._products:
            if text and text not in normalize(p["name"]) and text not in normalize(p["code"]):
                continue
            if p.get("sale_until"):  # a dish has no cost price
                price = f"giá bán {p['fixed_price']} RUB" if p.get("fixed_price") else "chưa có giá bán"
            else:
                price = f"{p['cost_price']:.0f} RUB vốn"
            item = QListWidgetItem(f"{p['code']} — {p['name']} ({price})")
            item.setData(256, p["code"])  # Qt.UserRole == 256
            self.list_widget.addItem(item)

    def _pick(self, item: QListWidgetItem):
        self.selected_code = item.data(256)
        self.accept()

    def _confirm(self):
        item = self.list_widget.currentItem()
        if item is not None:
            self.selected_code = item.data(256)
        self.accept()


class BotSyncSettingsDialog(QDialog):
    """Worker URL + Mã đồng bộ (SYNC_SECRET) for pulling online orders
    from the bot -- see shop.core.online_orders.sync_from_bot and
    bot/README.md's "Cài secret để app máy tính đồng bộ đơn hàng online"."""

    def __init__(self, parent=None, worker_url: str = "", sync_secret: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Cài đặt đồng bộ đơn hàng online")

        self.url_edit = QLineEdit(worker_url)
        self.url_edit.setPlaceholderText("https://705bot-telegram.<ten-ban>.workers.dev")
        self.secret_edit = QLineEdit(sync_secret)
        self.secret_edit.setEchoMode(QLineEdit.EchoMode.Password)

        form = QFormLayout()
        form.addRow("Worker URL:", self.url_edit)
        form.addRow("Mã đồng bộ (SYNC_SECRET):", self.secret_edit)

        note = QLabel(
            "Lấy 2 giá trị này từ lúc cài đặt bot (bot/README.md, bước 7 và 10).\n"
            "Chỉ cần nhập 1 lần, app tự nhớ cho lần sau."
        )
        note.setWordWrap(True)

        buttons = _ok_cancel(self, self.accept)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return self.url_edit.text().strip(), self.secret_edit.text().strip()


class CustomerPickerDialog(QDialog):
    """Search-and-pick an existing customer, or create a new one on the
    spot -- used when converting an online order to a real invoice,
    pre-filled with the name/phone Telegram gave for that order."""

    def __init__(self, parent, conn, customers: list[dict], suggested_name: str = "", suggested_phone: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Chọn khách hàng")
        self.resize(504, 576)  # 420x480 * 1.2 (request #3, lần 19)
        self.conn = conn
        self._customers = customers
        self._suggested_name = suggested_name
        self._suggested_phone = suggested_phone
        self.selected_customer_id: int | None = None

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Gõ để tìm theo tên...")
        self.search_edit.textChanged.connect(self._refilter)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(self._pick)

        new_btn = QPushButton("+ Tạo khách hàng mới…")
        new_btn.clicked.connect(self._create_new)

        buttons = _ok_cancel(self, self._confirm)

        layout = QVBoxLayout(self)
        layout.addWidget(self.search_edit)
        layout.addWidget(self.list_widget)
        layout.addWidget(new_btn)
        layout.addWidget(buttons)

        self._refilter("")

    def _refilter(self, text: str):
        text = normalize(text)
        self.list_widget.clear()
        for c in self._customers:
            if text and text not in normalize(c["name"]):
                continue
            item = QListWidgetItem(c["name"])
            item.setData(256, c["id"])  # Qt.UserRole == 256
            self.list_widget.addItem(item)

    def _pick(self, item: QListWidgetItem):
        self.selected_customer_id = item.data(256)
        self.accept()

    def _confirm(self):
        item = self.list_widget.currentItem()
        if item is not None:
            self.selected_customer_id = item.data(256)
            self.accept()
        else:
            QMessageBox.information(self, "Chưa chọn khách hàng", "Hãy chọn 1 khách hàng trong danh sách, hoặc tạo mới.")

    def _create_new(self):
        from shop.core.customers import add_customer

        dialog = CustomerDialog(self)  # customer=None -> "Thêm khách hàng" title
        dialog.name_edit.setText(self._suggested_name)
        dialog.contact_edit.setText(self._suggested_phone)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            values = dialog.values()
            self.selected_customer_id = add_customer(self.conn, **values)
            self.accept()


class CustomLineDialog(QDialog):
    """A one-off invoice line with no catalog product behind it --
    request #4, lần 19: a service fee the owner types in by hand per
    order, with whatever price they decide (not derived from any
    cost_price/markup)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Thêm phí / giảm giá")

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Vd: Phí vận chuyển, Giảm giá khách quen, Ưu đãi...")
        self.price_spin = QDoubleSpinBox()
        self.price_spin.setRange(-10_000_000, 10_000_000)
        self.price_spin.setToolTip("Nhập số ÂM (vd -100) để giảm giá / ưu đãi, số dương để thu thêm phí.")
        self.price_spin.setDecimals(0)
        self.price_spin.setSuffix(" RUB")
        self.qty_spin = QDoubleSpinBox()
        self.qty_spin.setRange(0.01, 100_000)
        self.qty_spin.setDecimals(2)
        self.qty_spin.setValue(1)

        form = QFormLayout()
        form.addRow("Tên phí:", self.name_edit)
        form.addRow("Đơn giá:", self.price_spin)
        form.addRow("Số lượng:", self.qty_spin)
        form.addRow(QLabel("Giảm giá: nhập đơn giá số ÂM, ví dụ -100."))

        buttons = _ok_cancel(self, self._confirm)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _confirm(self):
        if not self.name_edit.text().strip():
            QMessageBox.information(self, "Chưa nhập tên phí", "Gõ tên cho khoản phí này trước.")
            return
        self.accept()

    def values(self) -> dict:
        return {
            "name": self.name_edit.text().strip(),
            "unit_price": int(self.price_spin.value()),
            "qty": self.qty_spin.value(),
        }


class TypedConfirmDialog(QDialog):
    """A confirmation stronger than a Yes/No QMessageBox, for the two
    actions in shop.ui.settings_page that permanently destroy real data
    (factory reset, importing a package) -- the OK button stays disabled
    until the user types the exact confirm word, so a reflexive
    double-click or Enter-key habit can't trigger it by accident."""

    def __init__(self, parent, title: str, message: str, confirm_word: str = "XOA"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(576, 0)  # 480x0 * 1.2 (request #3, lần 19)
        self._confirm_word = confirm_word

        label = QLabel(message)
        label.setWordWrap(True)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText(f'Gõ "{confirm_word}" để xác nhận')
        self.edit.textChanged.connect(self._update_ok_enabled)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)

        layout = QVBoxLayout(self)
        layout.addWidget(label)
        layout.addWidget(self.edit)
        layout.addWidget(self.buttons)

    def _update_ok_enabled(self, text: str):
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(text.strip().upper() == self._confirm_word)
