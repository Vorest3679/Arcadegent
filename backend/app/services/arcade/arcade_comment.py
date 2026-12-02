"""Sanitize free-form arcade comments that may contain scraped HTML.

The catalog's shop-level comment is user/operator supplied and sometimes
contains raw HTML such as QQ group links. Only links and line breaks have
display meaning; every other tag is dropped while its surrounding text is
kept and escaped. The result is safe HTML that clients may render after
their own sanitization pass.
"""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit

_ALLOWED_LINK_SCHEMES = frozenset({"http", "https"})
_MAX_HREF_LENGTH = 2048
_LINK_ATTRIBUTES = 'target="_blank" rel="noopener noreferrer"'
_SKIP_CONTENT_TAGS = frozenset({"script", "style"})
_TAG_PATTERN = re.compile(r"</?[a-zA-Z][^>]*>")


def _safe_href(value: str) -> str | None:
    href = value.strip()
    if not href or len(href) > _MAX_HREF_LENGTH:
        return None
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in href):
        return None
    try:
        parts = urlsplit(href)
    except ValueError:
        return None
    if parts.scheme.lower() not in _ALLOWED_LINK_SCHEMES or not parts.netloc:
        return None
    return href


def _plain_text_to_html(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return escape(normalized, quote=False).replace("\n", "<br />")


class _CommentHtmlSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._anchor_open = False
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "br":
            self._parts.append("<br />")
            return
        if tag != "a" or self._anchor_open:
            return
        href = next((value for name, value in attrs if name == "href" and value), None)
        safe_href = _safe_href(href) if href else None
        if safe_href is None:
            return
        self._anchor_open = True
        self._parts.append(f'<a href="{escape(safe_href, quote=True)}" {_LINK_ATTRIBUTES}>')

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Self-closing anchors carry no text; only line breaks are meaningful.
        if tag == "br" and not self._skip_depth:
            self._parts.append("<br />")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_CONTENT_TAGS:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "a" and self._anchor_open:
            self._parts.append("</a>")
            self._anchor_open = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth or not data:
            return
        self._parts.append(_plain_text_to_html(data))

    def close(self) -> None:
        super().close()
        if self._anchor_open:
            self._parts.append("</a>")
            self._anchor_open = False

    def rendered(self) -> str:
        return "".join(self._parts).strip()


def sanitize_comment_html(value: str | None) -> str | None:
    """Return display-safe HTML for one shop comment, or ``None`` when empty."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if not _TAG_PATTERN.search(text):
        return _plain_text_to_html(text) or None
    parser = _CommentHtmlSanitizer()
    parser.feed(text)
    parser.close()
    return parser.rendered() or None
