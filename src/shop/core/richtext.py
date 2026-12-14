"""Telegram-style text formatting for a dish's description, ingredients and name origin.

Stored in the same text columns as before, as plain text with a few tags:
<b> bold, <i> italic, <u> underline, <s> strikethrough, <code> monospace.
Only & < > are escaped (&amp; &lt; &gt;), so old plain text stays valid as it is.
Tags never span a line break (they are closed and reopened), so the website can
show an ingredient list line by line. Anything else in angle brackets is plain text.
"""
import re

TAGS = ("b", "i", "u", "s", "code")
_TOKEN = re.compile(r"<(/?)(b|i|u|s|code)>")
_ENTITY = re.compile(r"&(amp|lt|gt);")
_ENTITY_VALUE = {"amp": "&", "lt": "<", "gt": ">"}

Run = tuple[str, frozenset]  # (text, set of tag names); text may contain "\n"


def parse(markup: str) -> list[Run]:
    """Markup -> runs of (text, tags). Unmatched or unknown tags are kept as text."""
    runs: list[Run] = []
    active: list[str] = []
    pos = 0

    def emit(raw: str) -> None:
        if raw:
            runs.append((_ENTITY.sub(lambda m: _ENTITY_VALUE[m.group(1)], raw), frozenset(active)))

    closers = {t: markup.count(f"</{t}>") for t in TAGS}
    for m in _TOKEN.finditer(markup or ""):
        closing, tag = m.group(1) == "/", m.group(2)
        if closing and tag not in active:
            continue  # stray closer: stays in the text
        if not closing and (tag in active or closers[tag] == 0):
            continue  # nested twice, or never closed: stays in the text
        emit(markup[pos:m.start()])
        pos = m.end()
        if closing:
            active.remove(tag)
        else:
            active.append(tag)
    emit((markup or "")[pos:])
    return runs


def serialize(runs: list[Run]) -> str:
    """Runs -> markup, closing and reopening tags around every line break."""
    out: list[str] = []
    open_tags: list[str] = []

    def switch(wanted: frozenset) -> None:
        # Close back to the first tag that is no longer wanted, then open what is missing.
        while any(t not in wanted for t in open_tags):
            out.append(f"</{open_tags.pop()}>")
        for t in TAGS:
            if t in wanted and t not in open_tags:
                open_tags.append(t)
                out.append(f"<{t}>")

    for text, tags in runs:
        for i, line in enumerate(text.split("\n")):
            if i:
                switch(frozenset())
                out.append("\n")
            if line:
                switch(frozenset(tags))
                out.append(line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    switch(frozenset())
    return "".join(out)


def to_plain(markup: str) -> str:
    return "".join(text for text, _ in parse(markup))
