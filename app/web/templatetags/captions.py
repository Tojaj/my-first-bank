"""Captions, which are plain text that a parent typed."""

import re

from django import template
from django.utils.html import conditional_escape, format_html
from django.utils.safestring import SafeString, mark_safe

register = template.Library()

_ADDRESS = re.compile(r"""\bhttps?://[^\s<>"]+""", re.IGNORECASE)
_PUNCTUATION = ".,;:!?'“”„«»)"


@register.filter
def with_links(text: str) -> SafeString:
    """Escaped text in which only `http://` and `https://` addresses are links.

    Not Django's `urlize`, which also makes links of e-mails and of words such as `lego.cz`.
    """
    parts: list[str] = []
    end = 0
    for found in _ADDRESS.finditer(text):
        address = _without_punctuation(found[0])
        if address.endswith("/") and address.count("/") == 2:
            continue  # nothing after `https://`
        parts.append(conditional_escape(text[end : found.start()]))
        parts.append(format_html('<a href="{0}" rel="noopener noreferrer">{0}</a>', address))
        end = found.start() + len(address)
    parts.append(conditional_escape(text[end:]))
    return mark_safe("".join(parts))  # noqa: S308 - every part is escaped above


def _without_punctuation(address: str) -> str:
    """The address without the punctuation of the sentence that follows it."""
    while address[-1] in _PUNCTUATION:
        # A bracket that was opened inside belongs to the address.
        if address[-1] == ")" and address.count("(") >= address.count(")"):
            break
        address = address[:-1]
    return address
