"""Common parts of the pages: `{% warning %}...{% endwarning %}` and so on.

Their HTML is in `templates/web/parts/`, so that a change of the design touches one place. The
fields of a form are `{% include "web/parts/fields.html" %}`. The classes are explained in
`docs/design/README.md`.
"""

from django import template
from django.conf import settings
from django.template.loader import render_to_string
from django.utils.html import format_html
from django.utils.safestring import SafeString

from domain.ledger import Metrics
from web.charts import SourceRing, source_ring
from web.looks import look_at

register = template.Library()

register.filter("look_at", look_at)


def _part(name: str, content: str, **context: str) -> SafeString:
    # The content is a rendered part of a template, so it is escaped already.
    return render_to_string(f"web/parts/{name}.html", {"content": content, **context})


@register.simple_tag
def icon(name: str) -> SafeString:
    """An icon of `parts/icons.html`. Hidden from screen readers, so the text must say it all."""
    # The arrow at the end of a card or a row has a color of its own and moves on hover.
    look = "icon next" if name == "next" else "icon"
    return format_html('<svg class="{}" aria-hidden="true"><use href="#i-{}"/></svg>', look, name)


@register.simple_tag
def languages() -> list[tuple[str, str]]:
    """Codes and names, each name in its own language; Django's own tag would translate them."""
    return settings.LANGUAGES


# The class and the icon of each kind of message.
_MESSAGES = {
    "done": ("ok", "check"),
    "wait": ("wait", "history"),
    "info": ("plain-note", "info"),
    "archived": ("plain-note", "archive"),
}


@register.simple_block_tag
def message(content: str, kind: str = "done") -> SafeString:
    """What happened, or what goes on."""
    look, name = _MESSAGES[kind]
    return _part("message", content, look=look, icon=name)


@register.simple_block_tag
def warning(content: str, kind: str = "error") -> SafeString:
    """What went wrong, or with `"warn"` what the parent must know before going on."""
    return _part("warning", content, look=kind)


@register.simple_block_tag
def buttons(content: str) -> SafeString:
    return _part("buttons", content)


@register.simple_block_tag
def card(content: str, heading: str = "") -> SafeString:
    """Things that belong together, such as one envelope."""
    return _part("card", content, heading=heading)


@register.filter
def ring(metrics: Metrics) -> SourceRing | None:
    """The drawing for `parts/metrics.html`."""
    return source_ring(metrics.own_deposits, metrics.bonuses, metrics.interest)
