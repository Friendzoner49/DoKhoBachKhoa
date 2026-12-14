"""A small text box with Telegram-style formatting (bold, italic, underline,
strikethrough, monospace) and the same keyboard shortcuts as Telegram."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QKeySequence, QShortcut, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import QHBoxLayout, QTextEdit, QToolButton, QVBoxLayout, QWidget

from shop.core import richtext

_MONO = "mono"
# name -> (button text, tooltip, shortcut)
_BUTTONS = {
    "b": ("B", "Đậm", "Ctrl+B"),
    "i": ("I", "Nghiêng", "Ctrl+I"),
    "u": ("U", "Gạch chân", "Ctrl+U"),
    "s": ("S", "Gạch ngang", "Ctrl+Shift+X"),
    "code": ("M", "Chữ đơn cách (monospace)", "Ctrl+Shift+M"),
}
CLEAR_SHORTCUT = "Ctrl+Shift+N"
BULLET = "• "
BULLET_TRIGGERS = ("-", "*")


class RichTextEdit(QTextEdit):
    """Edits plain text with formatting; markup()/setMarkup() convert to the stored text
    form of shop.core.richtext. Pasting always arrives as plain text."""

    def __init__(self, text: str = "", placeholder: str = ""):
        super().__init__()
        self.setAcceptRichText(False)
        if placeholder:
            self.setPlaceholderText(placeholder)
        self.setMarkup(text)
        for name, (_label, tip, key) in _BUTTONS.items():
            self._shortcut(key, lambda n=name: self.toggle(n))
        self._shortcut(CLEAR_SHORTCUT, self.clear_format)

    def _shortcut(self, key: str, slot) -> None:
        sc = QShortcut(QKeySequence(key), self)
        sc.setContext(Qt.ShortcutContext.WidgetShortcut)
        sc.activated.connect(slot)

    def keyPressEvent(self, event) -> None:
        """Bullet lists like Telegram/Word: "-" or "*" then Space at a line start makes "• ";
        Enter on a bullet line starts the next bullet, Enter on an empty bullet ends the list."""
        key = event.key()
        cur = self.textCursor()
        if key == Qt.Key.Key_Space and not cur.hasSelection() and cur.positionInBlock() == 1 \
                and cur.block().text()[:1] in BULLET_TRIGGERS:
            fmt = self.currentCharFormat()
            cur.beginEditBlock()
            cur.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            cur.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
            cur.insertText(BULLET, fmt)
            cur.endEditBlock()
            self.setTextCursor(cur)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not cur.hasSelection() \
                and cur.block().text().startswith(BULLET) and cur.positionInBlock() >= len(BULLET):
            if cur.block().text() == BULLET:
                cur.beginEditBlock()
                cur.movePosition(QTextCursor.MoveOperation.StartOfBlock)
                cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                cur.removeSelectedText()
                cur.endEditBlock()
                self.setTextCursor(cur)
                return
            cur.beginEditBlock()
            cur.insertBlock()
            cur.insertText(BULLET)
            cur.endEditBlock()
            self.setTextCursor(cur)
            return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source) -> None:
        if source.hasText():
            self.insertPlainText(source.text())

    # ---- formatting ----
    @staticmethod
    def _tags_of(fmt: QTextCharFormat) -> set[str]:
        tags = set()
        if fmt.fontWeight() >= QFont.Weight.Bold:
            tags.add("b")
        if fmt.fontItalic():
            tags.add("i")
        if fmt.fontUnderline():
            tags.add("u")
        if fmt.fontStrikeOut():
            tags.add("s")
        if fmt.property(QTextFormat.Property.UserProperty) == _MONO:
            tags.add("code")
        return tags

    @staticmethod
    def _format_for(tags) -> QTextCharFormat:
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Weight.Bold if "b" in tags else QFont.Weight.Normal)
        fmt.setFontItalic("i" in tags)
        fmt.setFontUnderline("u" in tags)
        fmt.setFontStrikeOut("s" in tags)
        if "code" in tags:
            fmt.setFontFamilies(["Consolas", "Courier New", "monospace"])
            fmt.setProperty(QTextFormat.Property.UserProperty, _MONO)
        return fmt

    def is_active(self, name: str) -> bool:
        return name in self._tags_of(self.currentCharFormat())

    def toggle(self, name: str) -> None:
        """Turn `name` on or off for the selection (or for what is typed next)."""
        cur = self.textCursor()
        turn_on = not self.is_active(name)
        if cur.hasSelection():
            # Per fragment, so the other styles inside the selection are kept.
            start, end = cur.selectionStart(), cur.selectionEnd()
            probe = QTextCursor(self.document())
            probe.setPosition(start)
            all_on = True
            pos = start
            while pos < end:
                probe.setPosition(pos + 1)
                if name not in self._tags_of(probe.charFormat()):
                    all_on = False
                    break
                pos += 1
            turn_on = not all_on
            fmt_cursor = QTextCursor(self.document())
            fmt_cursor.beginEditBlock()
            pos = start
            while pos < end:
                fmt_cursor.setPosition(pos)
                fmt_cursor.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
                tags = self._tags_of(fmt_cursor.charFormat())
                tags = tags | {name} if turn_on else tags - {name}
                if fmt_cursor.selectedText() != " ":
                    fmt_cursor.setCharFormat(self._format_for(tags))
                pos += 1
            fmt_cursor.endEditBlock()
        else:
            tags = self._tags_of(self.currentCharFormat())
            self.setCurrentCharFormat(self._format_for(tags | {name} if turn_on else tags - {name}))
        self.setFocus()
        self.format_changed()

    def clear_format(self) -> None:
        cur = self.textCursor()
        if cur.hasSelection():
            cur.setCharFormat(self._format_for(set()))
        else:
            self.setCurrentCharFormat(self._format_for(set()))
        self.format_changed()

    def format_changed(self) -> None:
        """Hook for the toolbar to refresh its pressed buttons."""

    # ---- stored text <-> document ----
    def setMarkup(self, markup: str) -> None:
        self.clear()
        cur = self.textCursor()
        for text, tags in richtext.parse(markup or ""):
            cur.insertText(text, self._format_for(tags))
        cur.setCharFormat(self._format_for(set()))
        self.setTextCursor(cur)
        self.document().setModified(False)
        self.moveCursor(QTextCursor.MoveOperation.Start)

    def markup(self) -> str:
        runs = []
        block = self.document().begin()
        first = True
        while block.isValid():
            if not first:
                runs.append(("\n", frozenset()))
            first = False
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    runs.append((frag.text().replace(" ", "\n"), frozenset(self._tags_of(frag.charFormat()))))
                it += 1
            block = block.next()
        return richtext.serialize(runs).strip()


class RichTextBox(QWidget):
    """RichTextEdit with its B / I / U / S / M buttons above it."""

    def __init__(self, text: str = "", placeholder: str = ""):
        super().__init__()
        self.edit = RichTextEdit(text, placeholder)
        self.buttons: dict[str, QToolButton] = {}
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(2)
        for name, (label, tip, key) in _BUTTONS.items():
            b = QToolButton()
            b.setText(label)
            b.setCheckable(True)
            b.setAutoRaise(True)
            b.setFixedSize(26, 24)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setToolTip(f"{tip} ({key})")
            font = b.font()
            font.setBold(name == "b")
            font.setItalic(name == "i")
            font.setUnderline(name == "u")
            font.setStrikeOut(name == "s")
            if name == "code":
                font.setFamily("Consolas")
            b.setFont(font)
            b.clicked.connect(lambda _checked=False, n=name: self.edit.toggle(n))
            bar.addWidget(b)
            self.buttons[name] = b
        clear = QToolButton()
        clear.setText("Xóa định dạng")
        clear.setAutoRaise(True)
        clear.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        clear.setToolTip(f"Bỏ hết định dạng ({CLEAR_SHORTCUT})")
        clear.clicked.connect(self.edit.clear_format)
        bar.addWidget(clear)
        bar.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(bar)
        layout.addWidget(self.edit)
        self.edit.currentCharFormatChanged.connect(lambda *_: self._sync_buttons())
        self.edit.cursorPositionChanged.connect(self._sync_buttons)

    def _sync_buttons(self) -> None:
        for name, b in self.buttons.items():
            b.setChecked(self.edit.is_active(name))
