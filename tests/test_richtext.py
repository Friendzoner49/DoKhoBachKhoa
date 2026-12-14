"""Telegram-style formatting of a dish's texts (13/12/2026)."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor

from shop.core import richtext
from shop.ui.rich_edit import RichTextBox


def test_markup_round_trip_and_plain_text_untouched():
    text = "Giòn <b>đậm</b> và <i>nghiêng <u>gạch</u></i>\n<s>bỏ</s> <code>m</code> A & B"
    runs = richtext.parse(text)
    assert richtext.to_plain(text) == "Giòn đậm và nghiêng gạch\nbỏ m A & B"
    assert richtext.serialize(runs) == text.replace("A & B", "A &amp; B")
    assert richtext.serialize(richtext.parse("Tiêu\nHành")) == "Tiêu\nHành"  # old plain text stays as is


def test_tags_do_not_span_lines_and_stray_tags_stay_text():
    runs = [("một\nhai", frozenset({"b"}))]
    assert richtext.serialize(runs) == "<b>một</b>\n<b>hai</b>"
    assert richtext.to_plain("a <b>chưa đóng và </i> thừa <x>") == "a <b>chưa đóng và </i> thừa <x>"
    assert richtext.serialize([("1 < 2 > 0", frozenset())]) == "1 &lt; 2 &gt; 0"
    assert richtext.to_plain("1 &lt; 2") == "1 < 2"


def test_editor_buttons_and_shortcuts_format_the_selection(qapp):
    box = RichTextBox("Bánh gối giòn")
    edit = box.edit
    cur = edit.textCursor()
    cur.setPosition(0)
    cur.setPosition(5, QTextCursor.MoveMode.KeepAnchor)  # "Bánh "
    edit.setTextCursor(cur)
    box.buttons["b"].click()
    assert edit.markup() == "<b>Bánh </b>gối giòn"
    edit.toggle("i")
    assert edit.markup() == "<b><i>Bánh </i></b>gối giòn"
    edit.toggle("b")  # all bold -> off, italic stays
    assert edit.markup() == "<i>Bánh </i>gối giòn"
    edit.clear_format()
    assert edit.markup() == "Bánh gối giòn"


def test_setMarkup_shows_formatting_and_paste_is_plain(qapp):
    box = RichTextBox("<b>Đậm</b> thường\nDòng 2")
    assert box.edit.toPlainText() == "Đậm thường\nDòng 2"
    assert box.edit.markup() == "<b>Đậm</b> thường\nDòng 2"
    assert box.edit.acceptRichText() is False


def test_dialog_returns_markup_and_is_taller(qapp):
    from shop.ui.dialogs import ProductDialog

    dlg = ProductDialog(None)
    dlg.description_edit.setMarkup("<u>Giòn</u>")
    assert dlg.description_value() == "<u>Giòn</u>"
    assert dlg._text_tabs.height() >= 96 + 2 * dlg.fontMetrics().lineSpacing()


def test_dash_space_makes_a_bullet_and_enter_continues_it(qapp):
    from PySide6.QtTest import QTest
    edit = RichTextBox().edit
    QTest.keyClicks(edit, "- Ga")
    assert edit.toPlainText() == "• Ga"
    QTest.keyClick(edit, Qt.Key.Key_Return)
    QTest.keyClicks(edit, "Ca")
    assert edit.toPlainText() == "• Ga\n• Ca"
    QTest.keyClick(edit, Qt.Key.Key_Return)
    QTest.keyClick(edit, Qt.Key.Key_Return)  # empty bullet ends the list
    QTest.keyClicks(edit, "Het")
    assert edit.markup() == "• Ga\n• Ca\nHet"
    # a dash in the middle of a line, or without a space, stays a dash
    edit.setMarkup("")
    QTest.keyClicks(edit, "a - b -x")
    assert edit.toPlainText() == "a - b -x"
