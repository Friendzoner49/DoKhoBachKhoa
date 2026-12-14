"""One dish = one table row; its sizes are tabs of the edit form (13/12/2026)."""
from PySide6.QtWidgets import QMessageBox

from shop.core.products import gallery_list, get_product, list_products, set_gallery_filenames, set_image_filename, set_fixed_price, set_option, set_sale_until, upsert_product
from shop.ui.dialogs import ProductDialog
from shop.ui.products_page import ProductsPage


def _dish(conn, code, label, price):
    upsert_product(conn, code, f"Bánh gối - {label}", "set", 0, source="test")
    set_option(conn, code, "Bánh gối", label)
    set_fixed_price(conn, code, price)
    set_sale_until(conn, code, "2099-01-01")


def _page_with_two_sizes(conn):
    _dish(conn, "A1", "Set 3", 350)
    _dish(conn, "A2", "Set 5", 550)
    return ProductsPage(conn, kind="dish")


def test_two_sizes_are_one_row_with_a_price_range(conn, qapp):
    page = _page_with_two_sizes(conn)
    assert page.table.rowCount() == 1
    assert "2 cỡ" in page.table.item(0, 1).text() and "350 – 550" in page.table.item(0, 4).text()


def test_form_has_one_tab_per_size_and_swaps_fields(conn, qapp):
    page = _page_with_two_sizes(conn)
    page.table.selectRow(0)
    seen = {}

    def _look(self):
        seen["tabs"] = self.size_bar.count()
        seen["first"] = (self.code_edit.text(), self.fixed_price_spin.value())
        self.size_bar.setCurrentIndex(1)
        seen["second"] = (self.code_edit.text(), self.fixed_price_spin.value(), self.option_label_edit.text())
        return 0

    ProductDialog.exec, orig = _look, ProductDialog.exec
    try:
        page.edit_product()
    finally:
        ProductDialog.exec = orig
    assert seen == {"tabs": 2, "first": ("A1", 350), "second": ("A2", 550, "Set 5")}


def test_adding_a_tab_creates_a_size_and_closing_one_stops_selling_it(conn, qapp, monkeypatch):
    page = _page_with_two_sizes(conn)
    page.table.selectRow(0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)

    def _edit(self):
        self.subtitle_edit.setText("Bánh gối nhân thịt")
        self._add_size()
        self.code_edit.setText("A3")
        self.option_label_edit.setText("Set 10")  # the name fills itself in
        self.fixed_price_spin.setValue(900)
        self.size_bar.setCurrentIndex(0)
        self._on_size_close(0)  # drop Set 3
        self.accept()
        return 1

    monkeypatch.setattr(ProductDialog, "exec", _edit)
    page.edit_product()
    assert get_product(conn, "A3")["name"] == "Bánh gối - Set 10"
    assert (get_product(conn, "A3")["option_group"], get_product(conn, "A3")["fixed_price"]) == ("Bánh gối", 900)
    assert get_product(conn, "A1")["active"] == 0
    # the dish-level text reached every kept size
    assert {p["subtitle"] for p in list_products(conn) if p["option_group"] == "Bánh gối"} == {"Bánh gối nhân thịt"}
    assert page.table.rowCount() == 1 and "3 cỡ, nghỉ 1" in page.table.item(0, 1).text()


def test_two_sizes_need_distinct_size_names(conn, qapp, monkeypatch):
    page = _page_with_two_sizes(conn)
    page.table.selectRow(0)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))

    def _clash(self):
        self.size_bar.setCurrentIndex(1)
        self.option_label_edit.setText("Set 3")
        self.accept()
        return 0

    monkeypatch.setattr(ProductDialog, "exec", _clash)
    page.edit_product()
    assert warned and "trùng" in warned[0]


def test_closing_the_size_that_holds_the_photos_moves_them_to_the_remaining_size(conn, qapp, monkeypatch):
    """Only one size sold this week: the web reads photos from the size that is left."""
    page = _page_with_two_sizes(conn)
    set_image_filename(conn, "A1", "A1.jpg")
    set_gallery_filenames(conn, "A1", ["A1-g1.jpg"])
    page.table.selectRow(0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)

    def _edit(self):
        self._on_size_close(0)  # stop selling Set 3
        self.accept()
        return 1

    monkeypatch.setattr(ProductDialog, "exec", _edit)
    page.edit_product()
    assert get_product(conn, "A1")["active"] == 0
    kept = get_product(conn, "A2")
    assert (kept["image_filename"], gallery_list(kept)) == ("A1.jpg", ["A1-g1.jpg"])
    assert get_product(conn, "A1")["image_filename"] is None


def test_a_size_can_rest_this_round_and_come_back(conn, qapp, monkeypatch):
    """Kitchen sells only one cup size this week: the other size stays in the form, unticked."""
    page = _page_with_two_sizes(conn)
    set_image_filename(conn, "A1", "A1.jpg")
    page.table.selectRow(0)

    def _rest_set3(self):
        assert self.size_bar.count() == 2 and self.selling_check.isChecked()
        self.selling_check.setChecked(False)  # Set 3 rests
        assert self.size_bar.tabText(0).endswith("(nghỉ)")
        self.accept()
        return 1

    monkeypatch.setattr(ProductDialog, "exec", _rest_set3)
    page.edit_product()
    assert (get_product(conn, "A1")["active"], get_product(conn, "A2")["active"]) == (0, 1)
    assert get_product(conn, "A2")["image_filename"] == "A1.jpg"  # photos follow the size on sale
    page.refresh()
    assert page.table.rowCount() == 1 and "nghỉ 1" in page.table.item(0, 1).text()

    seen = {}

    def _bring_back(self):
        seen["tabs"] = self.size_bar.count()
        seen["current"] = self.code_edit.text()
        self.size_bar.setCurrentIndex(0)
        seen["rest"] = self.selling_check.isChecked()
        self.selling_check.setChecked(True)
        self.accept()
        return 1

    monkeypatch.setattr(ProductDialog, "exec", _bring_back)
    page.table.selectRow(0)
    page.edit_product()
    assert seen == {"tabs": 2, "current": "A2", "rest": False}
    assert get_product(conn, "A1")["active"] == 1


def test_cannot_rest_every_size(conn, qapp, monkeypatch):
    page = _page_with_two_sizes(conn)
    page.table.selectRow(0)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[1]))

    def _rest_all(self):
        for i in (0, 1):
            self.size_bar.setCurrentIndex(i)
            self.selling_check.setChecked(False)
        return int(self._check_sizes())

    monkeypatch.setattr(ProductDialog, "exec", _rest_all)
    page.edit_product()
    assert warned == ["Không có cỡ nào để bán"]
    assert get_product(conn, "A1")["active"] == 1
