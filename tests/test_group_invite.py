"""Thư mời thưởng món đăng vào nhóm (13/12/2026): chỉ khi bấm nút, đúng mẫu của chủ shop."""
import json

from shop.core import group_invite, stock
from shop.core.products import set_fixed_price, set_sale_until, upsert_product


def _dish(conn, code, name, unit, price, limit, until="2026-12-15", at="08:00"):
    upsert_product(conn, code, name, unit, 0, source="test")
    set_sale_until(conn, code, until, at)
    set_fixed_price(conn, code, price)
    if limit:
        stock.set_stock_limit(conn, code, limit)


def test_deadline_wording():
    f = group_invite.format_deadline
    assert f("2026-12-15", "08:00") == "8h sáng thứ Ba 15/12"
    assert f("2026-12-15", "18:30") == "18h30 tối thứ Ba 15/12"
    assert f("2026-12-20", None) == "hết ngày Chủ nhật 20/12"


def test_invite_matches_the_owners_template(conn):
    _dish(conn, "BMI", "Bánh mì pate xá xíu", "cái", 300, 3)
    _dish(conn, "SDN", "Sữa đậu nành", "cốc 500 ml", 100, 1)
    text = group_invite.build_invite(conn, ["BMI", "SDN"])
    assert text.startswith("**THƯ MỜI THƯỞNG MÓN**\nThưa đại gia đình cư dân Bách Khoa,\n\n")
    assert "• **Bánh mì pate xá xíu**: 300 ₽/cái, 3 suất\n" in text
    assert "• **Sữa đậu nành**: 100 ₽/cốc 500 ml, 1 suất\n" in text
    assert "**Hạn chót đặt món:** 8h sáng thứ Ba 15/12\n" in text
    assert "@BachHoa705_bot" in text and "Cơm nhà Toli" in text


def test_unlimited_dish_has_no_slot_count_and_earliest_deadline_wins(conn):
    _dish(conn, "A", "Món A", "phần", 100, None, until="2026-12-17")
    _dish(conn, "B", "Món B", "phần", 50, 2, until="2026-12-16", at="20:00")
    text = group_invite.build_invite(conn, ["A", "B"])
    assert "• **Món A**: 100 ₽/phần\n" in text
    assert "20h tối thứ Tư 16/12" in text


def test_photos_follow_the_dishes(conn, tmp_path):
    _dish(conn, "BMI", "Bánh mì", "cái", 300, 3)
    _dish(conn, "SDN", "Sữa đậu", "cốc", 100, 1)
    conn.execute("UPDATE products SET image_filename = 'bmi.jpg' WHERE code = 'BMI'")
    (tmp_path / "bmi.jpg").write_bytes(b"x")
    assert group_invite.invite_photos(conn, ["BMI", "SDN"], tmp_path) == [tmp_path / "bmi.jpg"]


def test_post_shows_the_plain_name_from_the_note_under_the_name(conn):
    _dish(conn, "BAMI02", "Kim Qua Xích Nhục Bì", "cái", 300, 3)
    _dish(conn, "SUDA5", "Sữa đậu nành - 500 ml", "Cốc 500ml", 100, 1)
    conn.execute("UPDATE products SET subtitle = 'Bánh mì pate xá xíu' WHERE code = 'BAMI02'")
    conn.execute(
        "UPDATE products SET subtitle = 'Sữa đậu nành', option_group = 'Ngọc Lộ Thanh Tuyền', option_label = 'Cốc 500ml' WHERE code = 'SUDA5'"
    )
    text = group_invite.build_invite(conn, ["BAMI02", "SUDA5"])
    assert "• **Bánh mì pate xá xíu**: 300 ₽/cái, 3 suất\n" in text
    assert "• **Sữa đậu nành**: 100 ₽/Cốc 500ml, 1 suất\n" in text


def test_post_sends_text_and_images_to_group_route(monkeypatch, tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"abc")
    seen = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true}'

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        seen["secret"] = req.get_header("X-sync-secret")
        seen["body"] = json.loads(req.data)
        return _Resp()

    monkeypatch.setattr("urllib.request.urlopen", fake)
    group_invite.post_group_invite("https://bot.example/", "s", "THƯ MỜI", [tmp_path / "a.jpg"])
    assert seen["url"] == "https://bot.example/group/post"
    assert seen["secret"] == "s"
    assert seen["body"]["text"] == "THƯ MỜI"
    assert seen["body"]["images"][0]["filename"] == "a.jpg"


def test_dialog_lists_open_dishes_and_fills_the_post(conn, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton

    from shop.ui.group_invite_dialog import GroupInviteDialog
    from shop.ui.products_page import ProductsPage

    _dish(conn, "BMI", "Bánh mì pate xá xíu", "cái", 300, 3, until="2099-12-15")
    dialog = GroupInviteDialog(conn, preselect="BMI")
    assert dialog.list.count() == 1
    assert "• **Bánh mì pate xá xíu**: 300 ₽/cái, 3 suất" in dialog.editor.toPlainText()
    assert dialog.post_button.isEnabled()
    dialog.list.item(0).setCheckState(Qt.CheckState.Unchecked)
    assert not dialog.post_button.isEnabled()

    def has_button(kind):
        page = ProductsPage(conn, kind=kind)
        return any(b.text().startswith("📣") and not b.isHidden() for b in page.findChildren(QPushButton))

    assert has_button("dish") and not has_button("grocery")
