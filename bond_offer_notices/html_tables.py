"""Stdlib HTML helpers for MOEX sitenews bodies."""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser


class TableExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._depth = 0
        self._current: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._current = []
        elif self._depth == 1 and tag == "tr":
            self._row = []
        elif self._depth == 1 and tag in {"td", "th"} and self._row is not None:
            self._cell = []
        elif self._cell is not None and tag == "br":
            self._cell.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell is not None:
            text = "".join(self._cell)
            text = re.sub(r"[ \t]+", " ", text)
            text = re.sub(r" *\n *", "\n", text).strip()
            self._row.append(text)
            self._cell = None
        elif tag == "tr" and self._row is not None and self._depth == 1:
            if any(cell.strip() for cell in self._row):
                self._current.append(self._row)
            self._row = None
        elif tag == "table" and self._depth:
            self._depth -= 1
            if self._depth == 0 and self._current is not None:
                self.tables.append(self._current)
                self._current = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def close(self) -> None:
        super().close()
        if self._current:
            self.tables.append(self._current)
            self._current = None
        self._depth = 0


def extract_tables(html: str) -> list[list[list[str]]]:
    parser = TableExtractor()
    parser.feed(html or "")
    parser.close()
    return parser.tables


def html_to_text(html: str) -> str:
    raw = html or ""
    raw = re.sub(r"(?i)<\s*br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</\s*(p|div|li|tr|h\d|ul|ol|table)\s*>", "\n", raw)
    raw = re.sub(r"(?i)<[^>]+>", " ", raw)
    text = unescape(raw).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{2,}", "\n", text)
    cut = text.find("Контактная информация для СМИ")
    if cut > 0:
        text = text[:cut]
    return text.strip()
