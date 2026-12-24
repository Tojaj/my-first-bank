"""Common parts of the pages: `{% warning %}...{% endwarning %}` and so on.

Their HTML is in `templates/web/parts/`, so that the design (#165) changes one place. The fields of
a form are `{% include "web/parts/fields.html" %}`.
"""

from django import template
from django.template.loader import render_to_string
from django.utils.safestring import SafeString

register = template.Library()


def _part(name: str, content: str, **context: str) -> SafeString:
    # The content is a rendered part of a template, so it is escaped already.
    return render_to_string(f"web/parts/{name}.html", {"content": content, **context})


@register.simple_block_tag
def message(content: str) -> SafeString:
    """What happened, or what goes on."""
    return _part("message", content)


@register.simple_block_tag
def warning(content: str) -> SafeString:
    """What went wrong, or what the parent must know before going on."""
    return _part("warning", content)


@register.simple_block_tag
def buttons(content: str) -> SafeString:
    return _part("buttons", content)


@register.simple_block_tag
def card(content: str, heading: str = "") -> SafeString:
    """Things that belong together, such as one envelope."""
    return _part("card", content, heading=heading)
