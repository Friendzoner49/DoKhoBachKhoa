import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shop.core.channel_announce import AnnounceError, announce_product
from shop.core.dish_notify import DishNotifyError, build_dish_message, notify_past_buyers, past_buyer_chats
from shop.core.reopen import dishes_to_reopen, reopen_dishes
from shop.core.products import (
    deadline_passed,
    gallery_list,
    get_food_tab_always,
    get_product,
    list_expired_dishes,
    list_categories,
    list_kitchens,
    list_option_groups,
    list_products,
    option_siblings,
    set_active,
    set_bulk_price_override,
    set_description,
    set_ingredients,
    set_name_origin,
    set_kitchen,
    set_subtitle,
    set_fixed_price,
    set_food_tab_always,
    set_gallery_filenames,
    set_image_filename,
    set_in_stock,
    set_option,
    set_sale_until,
    upsert_product,
)
from shop.core.stock import remaining, set_stock_limit
from shop.core.text import normalize
from shop.excel.catalog_export import export_catalog
from shop.paths import bot_sync_settings, site_repo_dir
from shop.tools.import_xlsx import import_catalog
from shop.ui.dialogs import HideExpiredDishesDialog, ProductDialog
from shop.ui.local_image import LocalImageError, apply_gallery_photo, apply_local_image, remove_gallery_photo
from shop.ui.publish_helper import ask_publish, publish_now
from shop.ui.reopen_dialog import ReopenDishesDialog

HEADERS = ["Mã hàng", "Tên mặt hàng", "Đơn vị", "Nhóm hàng", "Giá vốn", "SL sỉ", "Hạn đặt", "Tình trạng"]

# 28/10/2026: the 3 states a product can actually be SET to -- "Hết hạn
# đặt (web hiện xám)" (seen in the table's "Tình trạng" column) is a 4th
# DISPLAY-only state derived from sale_until, not something picked here;
# it clears itself once sale_until passes, see ProductDialog's date field.
STATUS_DANG_BAN = "Đang bán"
STATUS_TAM_HET = "Tạm hết hàng"
STATUS_NGUNG_BAN = "Ngừng bán"


def _controllable_status(product: dict) -> str:
    """Status derived purely from active/in_stock -- ignores sale_until,
    unlike the richer per-row text in refresh()."""
    if not product["active"]:
        return STATUS_NGUNG_BAN
    if not product["in_stock"]:
        return STATUS_TAM_HET
    return STATUS_DANG_BAN


class ProductsPage(QWidget):
    def __init__(self, conn: sqlite3.Connection, parent=None, kind: str = "all"):
        """kind: "dish" = only pre-order dishes (the "Món đặt trước" section), "grocery" = only
        dry goods, "all" = both (tests / old layout)."""
        super().__init__(parent)
        self.conn = conn
        self.kind = kind

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        # Bấm đúp 1 dòng mở chi tiết mặt hàng (request 03/11/2026) -- để
        # kiểm thử/đối chiếu tên tiếng Nga trước khi hàng về, không cần
        # chọn dòng rồi bấm "Sửa" riêng.
        self.table.itemDoubleClicked.connect(lambda _item: self.edit_product())
        # Click a column title to sort by it, again to reverse. Sorted by hand
        # (not setSortingEnabled) so pre-order dishes always stay above grocery.
        self._sort_column, self._sort_reverse = 1, False
        if kind == "dish":
            # A dish has no category, bulk quantity or cost price: leave those columns out.
            self.table.setHorizontalHeaderItem(4, QTableWidgetItem("Giá bán"))
            self.table.setColumnHidden(3, True)
            self.table.setColumnHidden(5, True)
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.sectionClicked.connect(self._on_header_clicked)

        add_btn = QPushButton("Thêm mặt hàng")
        add_btn.clicked.connect(self.add_product)
        edit_btn = QPushButton("Sửa")
        edit_btn.clicked.connect(self.edit_product)
        # 1 ô chọn trạng thái 3 nấc thay cho 3 nút riêng trước đây
        # ("Ngừng bán / Mở bán lại" và "🗑 Xóa khỏi danh mục" làm Y HỆT
        # nhau; "Hết hàng tạm thời / Còn hàng lại" tách biệt) — vẫn 2
        # cột dữ liệu active/in_stock như cũ, chỉ gộp GIAO DIỆN.
        self.status_combo = QComboBox()
        self.status_combo.addItems([STATUS_DANG_BAN, STATUS_TAM_HET, STATUS_NGUNG_BAN])
        self.status_combo.setToolTip(
            'Chọn trạng thái rồi bấm "Áp dụng". "Ngừng bán" ẩn hoàn toàn khỏi app/website\n'
            "(không xóa dữ liệu — hóa đơn cũ không bị ảnh hưởng, khôi phục lại được bất cứ lúc nào)."
        )
        apply_status_btn = QPushButton("Áp dụng")
        apply_status_btn.clicked.connect(self.apply_status)
        self.table.itemSelectionChanged.connect(self._sync_status_combo)
        import_btn = QPushButton("Nhập danh mục từ Excel…")
        import_btn.clicked.connect(self.import_from_excel)
        export_btn = QPushButton("Xuất danh mục ra Excel")
        export_btn.clicked.connect(self.export_excel)
        publish_btn = QPushButton("Cập nhật website giá")
        publish_btn.clicked.connect(self.publish_website)
        announce_btn = QPushButton("📢 Đăng lên kênh")
        announce_btn.clicked.connect(self.announce_to_channel)

        group_btn = QPushButton("📣 Đăng thư mời vào nhóm…")
        group_btn.setToolTip("Đăng bài \"Thư mời thưởng món\" kèm ảnh các món vào nhóm cư dân. Chỉ đăng khi bạn bấm.")
        group_btn.clicked.connect(self.post_group_invite)
        group_btn.setVisible(kind == "dish")

        buttons = QHBoxLayout()
        buttons.addWidget(add_btn)
        buttons.addWidget(edit_btn)
        buttons.addWidget(self.status_combo)
        buttons.addWidget(apply_status_btn)
        buttons.addWidget(import_btn)
        buttons.addStretch()
        buttons.addWidget(export_btn)
        buttons.addWidget(publish_btn)
        buttons.addWidget(announce_btn)
        buttons.addWidget(group_btn)

        self.show_hidden_check = QCheckBox("Hiện cả mặt hàng đã ẩn/ngừng bán")
        self.show_hidden_check.stateChanged.connect(self.refresh)
        hide_expired_btn = QPushButton("Ẩn món hết hạn đặt…")
        hide_expired_btn.setToolTip("Chọn món ăn đặt trước đã qua hạn đặt để ẩn khỏi website ngay")
        hide_expired_btn.clicked.connect(self.hide_expired_dishes)
        self.reopen_btn = QPushButton("🔁 Mở bán lại món…")
        self.reopen_btn.setToolTip(
            "Mở bán lại món đang chọn (cả các cỡ của nó). Không chọn món nào: hiện mọi món đã qua hạn đặt.\n"
            "Mở xong, món sáng lại trên website để khách đặt."
        )
        self.reopen_btn.clicked.connect(self.reopen_selected)
        second_row = QHBoxLayout()
        second_row.addWidget(self.show_hidden_check)
        second_row.addStretch()
        self.food_tab_check = QCheckBox('Luôn hiện tab "Món ăn đặt trước" trên web')
        self.food_tab_check.setToolTip(
            'Bỏ tick: web chỉ hiện tab "Món ăn đặt trước" khi có món.\n'
            'Tick: tab luôn hiện; chưa có món thì ghi "Hiện chưa có món nào đang nhận đặt".\n'
            'Web đổi sau khi bấm "Cập nhật website giá".'
        )
        self.food_tab_check.setChecked(get_food_tab_always(self.conn))
        self.food_tab_check.toggled.connect(self._on_food_tab_toggled)
        second_row.addWidget(self.food_tab_check)
        second_row.addWidget(self.reopen_btn)
        second_row.addWidget(hide_expired_btn)

        if kind == "dish":
            for w in (import_btn, export_btn, announce_btn):  # catalog tools of the dry-goods side
                w.setVisible(False)
        elif kind == "grocery":
            for w in (self.food_tab_check, hide_expired_btn, self.reopen_btn):  # dish-only controls
                w.setVisible(False)

        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addLayout(second_row)
        layout.addWidget(self.table)

        self.refresh()

    def refresh(self):
        # Default to active-only: discontinued/seasonal items marked "Xóa
        # khỏi danh mục" would otherwise pile up here forever (this is the
        # one place in the app that still listed them unconditionally --
        # everywhere else already filters active=0 out, see request from
        # 25/10/2026). The checkbox lets the owner still find/restore one.
        selected = self._selected_code()
        products = self._sorted(
            [
                p
                for p in list_products(self.conn, active_only=not self.show_hidden_check.isChecked())
                if self.kind == "all" or bool(p["sale_until"]) == (self.kind == "dish")
            ]
        )
        # Rows move when sorting/saving: drop the old position, reselect by code
        # below, so "Sửa"/"Áp dụng" can never hit a different item.
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        rows = self._display_rows(products)
        self.table.setRowCount(len(rows))
        self.table.horizontalHeader().setSortIndicator(
            self._sort_column,
            Qt.SortOrder.DescendingOrder if self._sort_reverse else Qt.SortOrder.AscendingOrder,
        )
        for row, (values, code, codes, group) in enumerate(rows):
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if group is not None:
                    item.setData(Qt.ItemDataRole.UserRole + 1, group)
                    item.setData(Qt.ItemDataRole.UserRole + 2, codes)
                    if col <= 1:
                        font = item.font()
                        font.setBold(True)
                        item.setFont(font)
                item.setData(Qt.ItemDataRole.UserRole, code)
                self.table.setItem(row, col, item)
        self.table.resizeColumnsToContents()
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == selected:
                self.table.selectRow(row)
                break

    def _status_text(self, p: dict) -> str:
        if not p["active"]:
            status = "Ngừng bán"
        elif not p["in_stock"]:
            status = "Tạm hết hàng"
        elif deadline_passed(p):
            status = "Hết hạn đặt (web hiện ở mục món đã từng bán)"
        else:
            status = "Còn hàng"
        left = remaining(self.conn, p) if p["sale_until"] and status == "Còn hàng" else None
        if left is not None:
            status = f"Còn {left}/{p['stock_limit']} suất" if left else f"Hết suất (0/{p['stock_limit']})"
        return status

    def _row_values(self, p: dict) -> list:
        return [
            p["code"],
            p["name"],
            p["unit"] or "",
            p["category"] or "",
            # a dish has no cost price: show what it sells for
            (f"{p['fixed_price']} ₽" if p["fixed_price"] else "chưa đặt giá") if p["sale_until"]
            else f"{p['cost_price']:.2f}",
            (f"{p['bulk_qty']:g}" + (" (giá riêng)" if p["bulk_price_override"] else "")) if p["bulk_qty"] else "",
            " ".join(filter(None, [p["sale_until"], p["sale_until_time"]])),
            self._status_text(p),
        ]

    def _display_rows(self, products: list[dict]) -> list[tuple]:
        """(values, code, group codes, group name) per table row. Sizes of one dish
        collapse into ONE bold row (13/12/2026); opening it shows the sizes as tabs.
        `code` = the row's own product (a dish row: its cheapest size)."""
        by_group: dict[str, list[dict]] = {}
        for p in products:
            if p["option_group"] and p["sale_until"]:
                by_group.setdefault(p["option_group"], []).append(p)
        if not self.show_hidden_check.isChecked():  # sizes resting this round still belong to the row
            have = {p["code"] for p in products}
            for p in list_products(self.conn, active_only=False):
                if (p["option_group"] in by_group and p["sale_until"] and not p["active"] and p["code"] not in have
                        and any(q["active"] for q in by_group[p["option_group"]])):
                    by_group[p["option_group"]].append(p)
        rows, done = [], set()
        for p in products:
            g = p["option_group"]
            if g not in by_group or len(by_group[g]) < 2:
                rows.append((self._row_values(p), p["code"], None, None))
                continue
            if g in done:
                continue
            done.add(g)
            sizes = sorted(by_group[g], key=lambda x: (x["fixed_price"] or 0, x["code"]))
            codes = [x["code"] for x in sizes]
            prices = [x["fixed_price"] for x in sizes if x["fixed_price"] and x["active"]] or [x["fixed_price"] for x in sizes if x["fixed_price"]]
            if not prices:
                price = "chưa đặt giá"
            elif min(prices) != max(prices):
                price = f"{min(prices)} – {max(prices)} ₽"
            else:
                price = f"{prices[0]} ₽"
            resting = [x for x in sizes if not x["active"]]
            selling = [x for x in sizes if x["active"]] or sizes
            statuses = {self._status_text(x) for x in selling}
            lead = selling[0]
            head = [
                lead["code"],
                f"{g}  ({len(sizes)} cỡ" + (f", nghỉ {len(resting)})" if resting else ")"),
                "", "", price, "",
                " ".join(filter(None, [lead["sale_until"], lead["sale_until_time"]])),
                statuses.pop() if len(statuses) == 1 else "Mỗi cỡ một tình trạng",
            ]
            rows.append((head, lead["code"], codes, g))
        return rows

    def _on_header_clicked(self, column: int):
        self._sort_reverse = column == self._sort_column and not self._sort_reverse
        self._sort_column = column
        self.refresh()

    def _sorted(self, products: list[dict]) -> list[dict]:
        """Pre-order dishes first, grocery below; inside each block what is on
        sale now comes first, then the clicked column. list_products already
        gives Vietnamese name order, which stays as the tie-break."""
        keys = [
            lambda p: p["code"],
            None,  # name: the order list_products returned
            lambda p: normalize(p["unit"] or ""),
            lambda p: normalize(p["category"] or ""),
            lambda p: p["cost_price"],
            lambda p: p["bulk_qty"] or 0,
            lambda p: (p["sale_until"] or "", p["sale_until_time"] or "24"),
            lambda p: (not p["active"], not p["in_stock"], deadline_passed(p)),  # on sale first
        ]
        key = keys[self._sort_column]
        if key is None:
            ordered = products[::-1] if self._sort_reverse else list(products)
        else:
            ordered = sorted(products, key=key, reverse=self._sort_reverse)
        return sorted(ordered, key=lambda p: (not p["sale_until"], not self._on_sale(p)))

    def _on_sale(self, p: dict) -> bool:
        """A customer can order it right now (not stopped, out of stock, past
        its deadline or out of portions)."""
        return bool(p["active"] and p["in_stock"]) and not deadline_passed(p) and remaining(self.conn, p) != 0

    def _selected_code(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def _selected_codes(self) -> list[str]:
        """The selected product, or every size when a dish row is selected."""
        code = self._selected_code()
        if code is None:
            return []
        return self.table.item(self.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole + 2) or [code]

    def _apply_dialog_image(self, dialog: ProductDialog, code: str) -> None:
        """Save/clear the product's photo after the product row itself
        is saved (apply_local_image needs the code to already exist for
        images/manifest.json's bookkeeping to make sense). Only touches
        anything if the user actually picked a new photo or explicitly
        cleared one this time."""
        picked = dialog.picked_image_path()
        if picked is not None:
            try:
                apply_local_image(self.conn, code, picked)
            except LocalImageError as exc:
                QMessageBox.warning(self, "Không lưu được ảnh", str(exc))
        elif dialog.image_removed():
            set_image_filename(self.conn, code, None)

    def _apply_dialog_gallery(self, dialog: ProductDialog, code: str) -> None:
        """Save/remove "Quà tặng" gallery photos after the row itself
        exists -- same deferred-apply reasoning as _apply_dialog_image."""
        for filename in dialog.gallery_removals():
            remove_gallery_photo(self.conn, code, filename)
        saved = {}
        for path in dialog.gallery_additions():
            try:
                saved[path] = apply_gallery_photo(self.conn, code, path)
            except LocalImageError as exc:
                QMessageBox.warning(self, "Không lưu được ảnh", str(exc))
        # Save the dragged order. A photo that failed to save has no filename.
        current = gallery_list(get_product(self.conn, code))
        ordered = [value if kind == "existing" else saved.get(value) for kind, value in dialog.gallery_order()]
        ordered = [f for f in ordered if f in current]
        ordered += [f for f in current if f not in ordered]
        if ordered != current:
            set_gallery_filenames(self.conn, code, ordered)

    def add_product(self):
        dialog = ProductDialog(
            self, categories=list_categories(self.conn), option_groups=list_option_groups(self.conn),
            kitchens=list_kitchens(self.conn), kind=None if self.kind == "all" else self.kind,
        )
        if dialog.exec():
            if dialog.is_dish():
                self._save_dish(dialog)
                return
            values = dialog.values()
            if not values["code"] or not values["name"]:
                QMessageBox.warning(self, "Thiếu thông tin", "Cần nhập mã hàng và tên mặt hàng.")
                return
            if get_product(self.conn, values["code"]) is not None:
                QMessageBox.warning(self, "Mã hàng đã tồn tại", f"Mã '{values['code']}' đã có trong danh mục. Chọn 'Sửa' để thay đổi mặt hàng đó.")
                return
            upsert_product(self.conn, **values)
            set_bulk_price_override(self.conn, values["code"], dialog.bulk_override_value())
            set_fixed_price(self.conn, values["code"], dialog.fixed_price_value())
            set_option(self.conn, values["code"], *dialog.option_value())
            set_sale_until(self.conn, values["code"], dialog.sale_until_value(), dialog.sale_until_time_value())
            set_stock_limit(self.conn, values["code"], dialog.stock_limit_value())
            set_description(self.conn, values["code"], dialog.description_value())
            set_ingredients(self.conn, values["code"], dialog.ingredients_value())
            set_subtitle(self.conn, values["code"], dialog.subtitle_value())
            set_kitchen(self.conn, values["code"], *dialog.kitchen_value())
            set_name_origin(self.conn, values["code"], dialog.name_origin_value())
            self._apply_dialog_image(dialog, values["code"])
            self._apply_dialog_gallery(dialog, values["code"])
            self.refresh()

    def _move_photos_to_lead(self, sizes: list[dict]) -> None:
        """The web reads a dish's photos from its cheapest size. If that size has none but
        another size does, move the references over (the files stay where they are, and
        only one code points at each, so deleting a photo later can't break another size)."""
        if len(sizes) < 2:
            return
        lead = sizes[0]
        if lead["image_filename"] or gallery_list(lead):
            return
        for other in sizes[1:]:
            if other["image_filename"] or gallery_list(other):
                set_image_filename(self.conn, lead["code"], other["image_filename"])
                set_gallery_filenames(self.conn, lead["code"], gallery_list(other))
                set_image_filename(self.conn, other["code"], None)
                set_gallery_filenames(self.conn, other["code"], [])
                return

    def _take_photos_from_removed(self, lead: str, removed: list[str]) -> None:
        """A closed size may be the one that held the dish's photos (e.g. only the 500 ml
        cup is still sold): hand them to the remaining lead size so the web keeps showing them."""
        lead_p = get_product(self.conn, lead)
        if lead_p["image_filename"] or gallery_list(lead_p):
            return
        for code in removed:
            other = get_product(self.conn, code)
            if other and (other["image_filename"] or gallery_list(other)):
                set_image_filename(self.conn, lead, other["image_filename"])
                set_gallery_filenames(self.conn, lead, gallery_list(other))
                set_image_filename(self.conn, code, None)
                set_gallery_filenames(self.conn, code, [])
                return

    def edit_product(self):
        code = self._selected_code()
        if code is None:
            return
        product = get_product(self.conn, code)
        siblings = option_siblings(self.conn, product, include_inactive=True)
        if len(siblings) > 1:
            # Sizes resting this round stay in the form; the dish's own record = its cheapest selling size.
            selling = [s for s in siblings if s["active"]] or siblings
            self._move_photos_to_lead(selling + [s for s in siblings if s not in selling])
            siblings = option_siblings(self.conn, get_product(self.conn, code), include_inactive=True)
            product = next((s for s in siblings if s["active"]), siblings[0])
            code = product["code"]
        dialog = ProductDialog(
            self,
            product=product,
            categories=list_categories(self.conn),
            option_groups=list_option_groups(self.conn),
            kitchens=list_kitchens(self.conn),
            reopenable=any(d["code"] == code for d in dishes_to_reopen(self.conn)),
            kind=None if self.kind == "all" else self.kind,
            siblings=siblings,
        )
        accepted = dialog.exec()
        if dialog.reopen_requested:
            self.reopen_dish(code)
        elif accepted and dialog.is_dish():
            self._save_dish(dialog, product)
        elif accepted:
            values = dialog.values()
            values["code"] = code  # code can't be changed in this dialog
            # Preserve the fields this dialog doesn't expose, so saving an
            # edit never silently reactivates a discontinued product or
            # clears a "tạm hết hàng" flag.
            values["active"] = product["active"]
            values["in_stock"] = product["in_stock"]
            upsert_product(self.conn, **values)
            set_bulk_price_override(self.conn, code, dialog.bulk_override_value())
            set_fixed_price(self.conn, code, dialog.fixed_price_value())
            set_option(self.conn, code, *dialog.option_value())
            set_sale_until(self.conn, code, dialog.sale_until_value(), dialog.sale_until_time_value())
            set_stock_limit(self.conn, code, dialog.stock_limit_value(), previous=product)
            set_description(self.conn, code, dialog.description_value())
            set_ingredients(self.conn, code, dialog.ingredients_value())
            set_subtitle(self.conn, code, dialog.subtitle_value())
            set_kitchen(self.conn, code, *dialog.kitchen_value())
            set_name_origin(self.conn, code, dialog.name_origin_value())
            self._apply_dialog_image(dialog, code)
            self._apply_dialog_gallery(dialog, code)
            self.refresh()

    def _save_dish(self, dialog: ProductDialog, old: dict | None = None) -> None:
        """Save a dish from its size tabs: one product per tab. Dish-level fields (texts,
        deadline, group name) are written to every size; photos go to the cheapest size
        (the web reads them there); a closed tab = that size stops selling."""
        sizes = dialog.size_results()
        taken = [x["code"] for x in sizes if x["code"] and (old is None or x["code"] not in
                 {s["code"] for s in option_siblings(self.conn, old, include_inactive=True)}) and get_product(self.conn, x["code"])]
        if taken:
            QMessageBox.warning(self, "Mã hàng đã tồn tại", f"Mã '{taken[0]}' đã có trong danh mục. Chọn mã khác.")
            return
        group = dialog.option_value()[0]
        for x in sizes:
            prev = get_product(self.conn, x["code"])
            upsert_product(
                self.conn, x["code"], x["name"], x["unit"] or None,
                prev["cost_price"] if prev else 0,
                bulk_qty=prev["bulk_qty"] if prev else 0,
                active=x["selling"],
            )
            set_fixed_price(self.conn, x["code"], x["price"] or None)
            set_option(self.conn, x["code"], group, x["label"] or None)
            set_sale_until(self.conn, x["code"], dialog.sale_until_value(), dialog.sale_until_time_value())
            set_stock_limit(self.conn, x["code"], x["limit"] or None, previous=prev)
            set_description(self.conn, x["code"], dialog.description_value())
            set_ingredients(self.conn, x["code"], dialog.ingredients_value())
            set_subtitle(self.conn, x["code"], dialog.subtitle_value())
            set_kitchen(self.conn, x["code"], *dialog.kitchen_value())
            set_name_origin(self.conn, x["code"], dialog.name_origin_value())
        for code in dialog.removed_codes():
            set_active(self.conn, code, False)
        # Renamed dish: sizes that are not in the form (already stopped) follow the new name.
        if old is not None and old["option_group"] and group != old["option_group"]:
            kept = {x["code"] for x in sizes} | set(dialog.removed_codes())
            for p in list_products(self.conn, active_only=False):
                if p["option_group"] == old["option_group"] and p["code"] not in kept:
                    set_option(self.conn, p["code"], group, p["option_label"])
        lead = min((x for x in sizes if x["selling"]), key=lambda x: (x["price"], x["code"]))["code"]
        self._take_photos_from_removed(lead, [x["code"] for x in sizes if x["code"] != lead] + dialog.removed_codes())
        self._apply_dialog_image(dialog, lead)
        self._apply_dialog_gallery(dialog, lead)
        self.refresh()

    def _sync_status_combo(self):
        """Shows the SELECTED row's current status in the combo, so
        picking a different row doesn't leave a stale choice sitting
        there from the row picked before it."""
        code = self._selected_code()
        if code is None:
            return
        product = get_product(self.conn, code)
        self.status_combo.blockSignals(True)
        self.status_combo.setCurrentText(_controllable_status(product))
        self.status_combo.blockSignals(False)

    def apply_status(self):
        code = self._selected_code()
        if code is None:
            return
        product = get_product(self.conn, code)
        target = self.status_combo.currentText()
        if target == _controllable_status(product):
            return  # no change picked -- nothing to do

        if target == STATUS_NGUNG_BAN:
            confirm = QMessageBox.question(
                self,
                "Ngừng bán",
                f'Ẩn hoàn toàn "{product["name"]}" khỏi app và website?\n\n'
                "Dữ liệu (giá, hóa đơn cũ có mặt hàng này) vẫn được giữ nguyên, không mất gì -- "
                'chỉ không còn hiện ra khi bán/tìm kiếm nữa. Có thể khôi phục lại sau bằng cách '
                'tích "Hiện cả mặt hàng đã ẩn/ngừng bán" rồi chọn lại trạng thái khác.\n\n'
                'Lưu ý: website chỉ cập nhật thật sau khi bạn bấm "Cập nhật website giá" -- '
                "trước đó khách vẫn thấy mặt hàng này trên web như cũ.",
            )
            if confirm != QMessageBox.StandardButton.Yes:
                self._sync_status_combo()
                return
            for c in self._selected_codes():  # a dish row = all its sizes
                set_active(self.conn, c, False)
        elif target == STATUS_TAM_HET:
            for c in self._selected_codes():
                set_active(self.conn, c, True)
                set_in_stock(self.conn, c, False)
        else:  # STATUS_DANG_BAN
            for c in self._selected_codes():
                set_active(self.conn, c, True)
                set_in_stock(self.conn, c, True)
        self.refresh()

    def _on_food_tab_toggled(self, checked: bool):
        set_food_tab_always(self.conn, checked)
        QMessageBox.information(
            self,
            "Tab Món ăn đặt trước",
            ('Tab "Món ăn đặt trước" sẽ luôn hiện trên web, kể cả khi chưa có món.' if checked
             else 'Tab "Món ăn đặt trước" sẽ chỉ hiện trên web khi có món.')
            + '\n\nBấm "Cập nhật website giá" để web đổi theo.',
        )

    def hide_expired_dishes(self):
        dishes = list_expired_dishes(self.conn)
        if not dishes:
            QMessageBox.information(self, "Ẩn món hết hạn đặt", "Không có món nào đã qua hạn đặt mà chưa ẩn.")
            return
        dialog = HideExpiredDishesDialog(dishes, self)
        if dialog.exec() != HideExpiredDishesDialog.DialogCode.Accepted:
            return
        codes = dialog.checked_codes()
        if not codes:
            return
        for code in codes:
            set_active(self.conn, code, False)
        self.refresh()
        ask_publish(self, f"Đã ẩn {len(codes)} món trong app. Website chỉ đổi sau khi cập nhật.")

    def reopen_selected(self):
        """Toolbar button: the selected dish if it is closed, else every closed dish."""
        code = self._selected_code()
        if code is not None and any(d["code"] == code for d in dishes_to_reopen(self.conn)):
            self.reopen_dish(code)
        else:
            self.reopen_dish(None)

    def reopen_dish(self, code: str | None):
        """Every closed size of the dish `code` belongs to; None = every closed dish."""
        dishes = dishes_to_reopen(self.conn)
        if code is not None:
            group = get_product(self.conn, code)["option_group"]
            dishes = [d for d in dishes if d["code"] == code or (group and d["option_group"] == group)]
        if not dishes:
            QMessageBox.information(self, "Mở bán lại món", "Chưa có món nào đã qua hạn đặt để mở bán lại.")
            return
        dialog = ReopenDishesDialog(dishes, self)
        if dialog.exec() != ReopenDishesDialog.DialogCode.Accepted:
            return
        limits = dialog.limits()
        try:
            reopen_dishes(self.conn, limits, dialog.sale_until(), dialog.sale_until_time())
        except ValueError as exc:
            QMessageBox.warning(self, "Chưa mở được", str(exc))
            return
        self.refresh()
        if not ask_publish(self, f"Đã mở bán lại {len(limits)} mã món trong app."):
            return
        # The site is current, so the link in a channel post works: offer one
        # post per dish (all sizes go in one post). Each asks before sending.
        posted = set()
        for code in limits:
            product = get_product(self.conn, code)
            key = product["option_group"] or code
            if key not in posted:
                posted.add(key)
                self.announce_product_code(code)

    def import_from_excel(self):
        path, _ = QFileDialog.getOpenFileName(self, "Nhập danh mục từ Excel", "", "Excel (*.xlsx)")
        if not path:
            return
        from pathlib import Path

        try:
            written, skipped = import_catalog(self.conn, Path(path))
        except Exception as exc:  # bad file, wrong sheet name, etc.
            QMessageBox.critical(self, "Nhập thất bại", str(exc))
            return
        self.refresh()
        QMessageBox.information(
            self,
            "Đã nhập danh mục",
            f"Thêm mới {written} mặt hàng, bỏ qua {skipped} mặt hàng đã có sẵn "
            "(không ghi đè giá đã sửa trong app).",
        )

    def export_excel(self):
        path, _ = QFileDialog.getSaveFileName(self, "Xuất danh mục ra Excel", "danh-muc-hang.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        from pathlib import Path

        export_catalog(self.conn, Path(path))
        QMessageBox.information(self, "Đã xuất", f"Đã lưu danh mục vào:\n{path}")

    def publish_website(self):
        publish_now(self)

    def post_group_invite(self):
        from shop.ui.group_invite_dialog import GroupInviteDialog

        GroupInviteDialog(self.conn, self, preselect=self._selected_code()).exec()

    def announce_to_channel(self):
        code = self._selected_code()
        if code is not None:
            self.announce_product_code(code)

    def announce_product_code(self, code: str):
        product = get_product(self.conn, code)
        if not product.get("sale_until"):
            confirm = QMessageBox.question(
                self,
                "Không phải món ăn đặt trước",
                "Mặt hàng này chưa đặt hạn đặt món (ô \"Món ăn đặt trước\"). Vẫn đăng lên kênh?",
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
        already_note = ""
        if product.get("channel_announced_at"):
            already_note = f'\n\n⚠️ Mặt hàng này ĐÃ đăng lên kênh lúc {product["channel_announced_at"]} -- đăng lại sẽ ra 1 tin MỚI (không thay thế tin cũ), kiểm tra kênh trước nếu không chắc có cần đăng lại không.'
        confirm = QMessageBox.question(
            self,
            "Đăng lên kênh",
            f'Đăng "{product["name"]}" lên kênh Telegram ngay bây giờ?\n\n'
            'Nhớ bấm "Cập nhật website giá" trước nếu đây là sản phẩm mới, '
            "để khách bấm link trong tin nhắn đặt được hàng ngay (ảnh được gửi kèm trực tiếp, "
            "không phụ thuộc website)." + already_note,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        worker_url, sync_secret = bot_sync_settings()
        try:
            announce_product(self.conn, code, worker_url, sync_secret, site_repo_dir() / "images")
        except AnnounceError as exc:
            QMessageBox.critical(self, "Đăng lên kênh thất bại", str(exc))
            return
        self.refresh()
        QMessageBox.information(self, "Đã đăng lên kênh", "Tin đã gửi tới kênh Telegram.")
        self._offer_notify_past_buyers(code, worker_url, sync_secret)

    def _offer_notify_past_buyers(self, code: str, worker_url: str, sync_secret: str):
        """Sau khi đăng món: hỏi gửi tin riêng (số suất + hạn đặt) cho khách đã từng mua món."""
        product = get_product(self.conn, code)
        if not product.get("sale_until"):
            return
        chats = past_buyer_chats(self.conn, [s["code"] for s in option_siblings(self.conn, product)])
        if not chats:
            return
        preview = build_dish_message(self.conn, product)
        ask = QMessageBox.question(
            self,
            "Báo khách đã từng mua",
            f"Có {len(chats)} khách đã từng đặt món này. Gửi cho mỗi người một tin riêng như dưới đây?\n\n{preview}",
        )
        if ask != QMessageBox.StandardButton.Yes:
            return
        try:
            sent, failed = notify_past_buyers(self.conn, product, worker_url, sync_secret, chats)
        except DishNotifyError as exc:
            QMessageBox.critical(self, "Gửi tin cho khách thất bại", str(exc))
            return
        note = f"Đã gửi {sent} khách."
        if failed:
            note += f" {failed} khách không nhận được (có thể đã chặn bot)."
        QMessageBox.information(self, "Báo khách đã từng mua", note)
