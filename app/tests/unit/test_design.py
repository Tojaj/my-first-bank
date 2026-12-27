"""The look of the pages: colors, icons and fonts (issue #165, docs/design/README.md)."""

import re
from pathlib import Path

import pytest

from web.charts import source_ring
from web.looks import look_at
from web.templatetags.bank import amount_size, between
from web.templatetags.ledger import ITEM_TYPES, item_icon, item_look
from web.templatetags.parts import icon

APP_DIR = Path(__file__).parents[2]
STATIC = APP_DIR / "web/static/web"
TEMPLATES = sorted((APP_DIR / "web/templates").rglob("*.html"))
CSS = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
ENVELOPES = [f".env-{number}" for number in range(1, 7)]


def declarations() -> dict[str, dict[str, str]]:
    """The declarations of each selector of the stylesheet; a later one wins."""
    found: dict[str, dict[str, str]] = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS):
        pairs = dict(re.findall(r"([\w-]+):([^;]+)", body))
        for selector in selectors.split(","):
            found.setdefault(selector.strip(), {}).update(pairs)
    return found


RULES = declarations()


def color(selector: str, name: str, look: str = "") -> tuple[float, float, float]:
    """A color of a rule, with the variables of an envelope if `look` is its class."""
    value = RULES[selector][name].split()[0]
    variables = RULES[":root"] | RULES.get(look, {})
    while variable := re.fullmatch(r"var\((--[\w-]+)\)", value):
        value = variables[variable[1]]
    digits = value.removeprefix("#")
    assert re.fullmatch(r"[0-9a-f]{3}|[0-9a-f]{6}", digits), (selector, name, value)
    if len(digits) == 3:
        digits = "".join(digit * 2 for digit in digits)
    red, green, blue = (int(digits[at : at + 2], 16) / 255 for at in (0, 2, 4))
    return red, green, blue


def luminance(rgb: tuple[float, float, float]) -> float:
    red, green, blue = (
        part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in rgb
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one: tuple[float, float, float], other: tuple[float, float, float]) -> float:
    """The ratio of WCAG 2.2, from 1 to 21."""
    lighter, darker = sorted((luminance(one), luminance(other)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def test_section_7_7_contrast_is_measured_as_in_wcag():
    assert contrast((0, 0, 0), (1, 1, 1)) == pytest.approx(21)
    assert contrast((1, 1, 1), (1, 1, 1)) == pytest.approx(1)


# Each pair: a rule with the color of the text, and a rule with the color behind it.
PAIRS = [
    ((".btn.primary", "color"), (".btn.primary", "background")),
    ((".btn.primary", "color"), (".btn.primary:hover", "background")),
    ((".btn.primary", "color"), (".btn.primary:active", "background")),
    ((".btn.secondary", "color"), (".btn.secondary", "background")),
    ((".btn.secondary", "color"), (".btn.secondary:hover", "background")),
    ((".btn.secondary", "color"), (".btn.secondary:active", "background")),
    ((".top.unlocked", "color"), (".top.unlocked", "background")),
    ((".btn.danger", "color"), (".btn.danger", "background")),
    ((".btn.danger-line", "color"), (".btn.danger-line", "background")),
    ((".btn.danger-line", "color"), (".btn.danger-line:active", "background")),
    ((".btn:disabled", "color"), (".btn:disabled", "background")),
    ((".banner.warn", "color"), (".banner.warn", "background")),
    ((".banner.error", "color"), (".banner.error", "background")),
    ((".banner.ok", "color"), (".banner.ok", "background")),
    ((".field-error", "color"), (".sheet", "background")),
    ((".sources dt", "color"), (".sheet", "background")),
    ((".history p", "color"), (".sheet", "background")),
    ((".totals", "color"), (".totals", "background")),
    ((".chart text", "fill"), (".sheet", "background")),
    ((".tip", "color"), (".tip", "background")),
    ((".menu", "color"), (".menu", "background")),
    ((".menu-list .danger", "color"), (".menu", "background")),
    ((".menu-list .danger", "color"), (".menu-list .danger:hover", "background")),
    ((".dot.own", "color"), (".dot.own", "background")),
    ((".dot.bonus", "color"), (".dot.bonus", "background")),
    ((".dot.interest", "color"), (".dot.interest", "background")),
]


@pytest.mark.parametrize(("text", "behind"), PAIRS, ids=lambda pair: " ".join(pair))
def test_section_7_7_contrast(text: tuple[str, str], behind: tuple[str, str]):
    assert contrast(color(*text), color(*behind)) >= 4.5


@pytest.mark.parametrize("look", ENVELOPES)
def test_section_7_7_contrast_on_the_colors_of_an_envelope(look: str):
    for shade in ("--top", "--mid", "--low"):
        behind = color(look, shade)
        for text in ("--e-ink", "--e-quiet"):
            assert contrast(color(look, text), behind) >= 4.5, (text, shade)
        assert contrast(color(":root", "--ink"), behind) >= 4.5, shade


@pytest.mark.parametrize("page", [".page", ".page.archived", *(f".page{e}" for e in ENVELOPES[1:])])
def test_section_7_7_contrast_on_the_background_of_a_page(page: str):
    for shade in ("--sky-a", "--sky-b", "--sky-c"):
        for text in ("--ink", "--quiet", "--action", "--interest-ink"):
            assert contrast(color(":root", text), color(page, shade)) >= 4.5, (text, shade)


# Icons


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda path: path.name)
def test_section_7_7_icons_are_hidden_from_screen_readers(template: Path):
    """Each drawing is hidden or has a text, and a button is never only an icon."""
    text = template.read_text(encoding="utf-8")
    # A drawing inside another one belongs to it.
    for tag in re.findall(r"<svg(?![^>]* overflow=)[^>]*>", text):
        assert 'aria-hidden="true"' in tag or re.search(r'role="img" aria-label="[^"]', tag), tag
    for tag, content in re.findall(r"<(?:a|button)\b(.*?)>(.*?)</(?:a|button)>", text, re.S):
        if not re.sub(r"\{% icon [^%]*%\}|<[^>]*>|\s", "", content):
            assert "aria-label" in tag, tag


@pytest.mark.parametrize("name", ["bonus", "next"])
def test_section_7_7_icon_tag_is_hidden_from_screen_readers(name: str):
    assert re.fullmatch(r'<svg [^>]*aria-hidden="true"[^>]*><use [^>]*/></svg>', icon(name))


def test_section_7_7_every_icon_exists():
    sprite = (APP_DIR / "web/templates/web/parts/icons.html").read_text(encoding="utf-8")
    drawn = set(re.findall(r'<symbol id="i-([\w-]+)"', sprite))
    used = set(re.findall(r'\{% icon "([\w-]+)"', "".join(t.read_text("utf-8") for t in TEMPLATES)))
    assert used <= drawn
    for kind in ITEM_TYPES:
        assert item_icon(kind) in drawn
        look = item_look(kind)
        assert not look or f".dot.{look}" in RULES


# Files


def test_nfr_1_1_stylesheet_uses_only_files_of_the_app():
    files = re.findall(r"url\(\"?([^)\"]+)\"?\)", CSS)
    assert files
    for name in files:
        assert (STATIC / name).is_file(), name
    assert "@import" not in CSS
    assert "SIL OPEN FONT LICENSE" in (STATIC / "fonts/OFL.txt").read_text(encoding="utf-8")


# What the templates need


def test_section_7_1_colors_repeat_after_six_envelopes():
    assert [look_at(position) for position in (0, 1, 5, 6)] == ["env-1", "env-2", "env-6", "env-1"]


@pytest.mark.parametrize(
    ("halers", "size"),
    [(0, ""), (999_999, ""), (1_000_000, "long"), (99_999_999, "long"), (100_000_000, "longer")],
)
def test_section_7_7_long_amount_is_smaller(halers: int, size: str):
    assert amount_size(halers) == size
    assert not size or f".amount.hero.{size}" in RULES


@pytest.mark.parametrize(("percent", "shown"), [(-1, 4), (50, 50), (250, 96)])
def test_opr_023_bubble_stays_above_the_bar(percent: int, shown: int):
    assert between(percent, "4 96") == shown


def test_fr_7_4_half_ring():
    ring = source_ring(5_000, 4_990, 10)
    assert ring is not None
    assert ring.total_halers == 10_000
    # 1 % is a gap, and the tiny part can still be seen.
    assert [(part.look, part.dash, part.offset) for part in ring.parts] == [
        ("own", "49.0 200", "-0.0"),
        ("bonus", "48.9 200", "-50.0"),
        ("interest", "0.5 200", "-99.9"),
    ]


def test_fr_7_4_half_ring_leaves_out_an_empty_source():
    ring = source_ring(0, 100, 0)
    assert ring is not None
    assert [part.look for part in ring.parts] == ["bonus"]


@pytest.mark.parametrize("sources", [(0, 0, 0), (100, -10, 5), (-1, 0, 0)])
def test_fr_7_4_no_ring_for_what_cannot_be_drawn(sources: tuple[int, int, int]):
    assert source_ring(*sources) is None
