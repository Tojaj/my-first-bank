"""Puts screens of the app into one picture: numbers, titles, frames and arrows (issue #259).

Everything is measured on the page that is shown, so nothing here knows where a button is. The
browser also draws the picture and writes it as WebP, so no image library is needed.
"""

import base64
from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from playwright.sync_api import Locator, Page

FONTS = Path(__file__).resolve().parents[2] / "web" / "static" / "web" / "fonts"

WIDTH = 390
# Around the button that is framed.
FRAME = 6
# Above and below a button for which a long page is cut.
AROUND_CUT_BUTTON = 16
# Above the element with which a screen starts.
AROUND_START = 16
# Free space that an arrow needs on both sides of its line.
AROUND_ARROW = 9

MARGIN = 30
GAP = 48
TITLE = 58
RED = "#e0322d"

type Point = tuple[float, float]


class Box(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float

    def moved(self, down: float) -> "Box":
        return self._replace(top=self.top + down, bottom=self.bottom + down)

    def wider(self, by: float) -> "Box":
        return Box(self.left - by, self.top - by, self.right + by, self.bottom + by)

    def touches(self, other: "Box") -> bool:
        return (
            self.left < other.right
            and other.left < self.right
            and self.top < other.bottom
            and other.top < self.bottom
        )


class Part(NamedTuple):
    """A strip of the page over its whole width."""

    top: float
    height: float


@dataclass(frozen=True)
class Screen:
    """What is shown of one page. `frame` and `texts` are measured from the top of the screen."""

    image: bytes
    left: float
    width: float
    parts: tuple[Part, ...]
    title: str = ""
    frame: Box | None = None
    texts: tuple[Box, ...] = ()

    @property
    def height(self) -> float:
        return sum(part.height for part in self.parts)


# Each line of a text and each icon of a button, from the top of the page.
_TEXTS = """() => {
  const boxes = [...document.querySelectorAll('.disc, .icon')].map(e => e.getBoundingClientRect());
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    if (!walker.currentNode.data.trim()) continue;
    const range = document.createRange();
    range.selectNodeContents(walker.currentNode);
    boxes.push(...range.getClientRects());
  }
  return boxes.filter(b => b.width > 1 && b.height > 1)
    .map(b => [b.left, b.top, b.right, b.bottom]);
}"""


def _settle(page: Page) -> None:
    """Bring the page to its top, where its header is, without focus and without a pointer."""
    page.mouse.move(0, 0)
    page.evaluate(
        "() => { document.activeElement?.blur(); scrollTo(0, 0); return document.fonts.ready; }"
    )


def _box(place: Locator) -> Box:
    """The box of what is on the page exactly once; its page must be scrolled to the top."""
    found = place.count()
    box = place.bounding_box() if found == 1 else None
    if box is None:
        raise LookupError(f"found {found} visible times instead of once: {place}")
    return Box(box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"])


def take_screen(
    page: Page, height: float, title: str = "", *, press: str = "", start: str = ""
) -> Screen:
    """A phone of this height with a frame around the button to `press`.

    It shows the page from the element `start`. If the button would be too low, the page is cut
    above it.
    """
    page.set_viewport_size({"width": WIDTH, "height": int(height)})
    _settle(page)
    page_height = page.evaluate("document.documentElement.scrollHeight")
    top = _box(page.locator(start)).top - AROUND_START if start else 0
    top = max(0, min(top, page_height - height))
    parts = (Part(top, height),)
    button = _box(page.locator(press)) if press else None
    if button is not None and button.bottom + AROUND_CUT_BUTTON > top + height:
        strip = button.bottom - button.top + 2 * AROUND_CUT_BUTTON
        parts = (Part(top, height - strip), Part(button.top - AROUND_CUT_BUTTON, strip))

    texts, shown = [], 0.0
    for part in parts:
        strip_of_page = Box(0, part.top, WIDTH, part.top + part.height)
        for values in page.evaluate(_TEXTS):
            if (text := Box(*values)).touches(strip_of_page):
                texts.append(text.moved(shown - part.top))
        shown += part.height
    # The button is always in the last part.
    down = height - parts[-1].height - parts[-1].top
    # An open menu belongs to the window: a picture of the whole page would move it.
    whole = page.locator(":popover-open").count() == 0
    return Screen(
        page.screenshot(full_page=whole, animations="disabled"),
        0,
        WIDTH,
        parts,
        title,
        button.moved(down).wider(FRAME) if button else None,
        tuple(texts),
    )


def take_part(page: Page, first: str, last: str = "", around: float = 0) -> Screen:
    """Only the page between two elements, or one element, with some space around."""
    page.set_viewport_size({"width": WIDTH, "height": 844})
    _settle(page)
    start = _box(page.locator(first))
    end = _box(page.locator(last)) if last else start
    top, bottom = max(0, start.top - around), end.bottom + around
    left = max(0, min(start.left, end.left) - around)
    right = min(WIDTH, max(start.right, end.right) + around)
    image = page.screenshot(full_page=True, animations="disabled")
    return Screen(image, left, right - left, (Part(top, bottom - top),))


def arrow_from(screen: Screen) -> list[Point]:
    """The way from the frame to the right edge of the screen, around every text."""
    frame = screen.frame
    if frame is None:
        raise LookupError(f"no button leads on from the screen {screen.title!r}")
    others = [text for text in screen.texts if not text.touches(frame)]

    def is_free(way: Sequence[Point]) -> bool:
        return not any(
            Box(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
            .wider(AROUND_ARROW)
            .touches(text)
            for a, b in pairwise(way)
            for text in others
        )

    x, y = (frame.left + frame.right) / 2, (frame.top + frame.bottom) / 2
    ways: list[list[Point]] = [[(frame.right, y), (screen.width, y)]]
    for away in range(16, 200, 2):
        for start, turn in (
            (frame.top, frame.top - away),
            (frame.bottom, frame.bottom + away),
        ):
            if AROUND_ARROW < turn < screen.height - AROUND_ARROW:
                ways.append([(x, start), (x, turn), (screen.width, turn)])
    way = next((way for way in ways if is_free(way)), None)
    if way is None:
        raise LookupError(f"no way for an arrow on the screen {screen.title!r}")
    return way


def _rounded(points: Sequence[Point], radius: float = 14) -> str:
    """An SVG path through the points with round corners."""
    path = f"M{points[0][0]} {points[0][1]}"
    for before, corner, after in zip(points, points[1:], points[2:], strict=False):
        ends = []
        for other in (before, after):
            dx, dy = other[0] - corner[0], other[1] - corner[1]
            length = abs(dx) + abs(dy)
            step = min(radius, length / 2) / length if length else 0
            ends.append((corner[0] + dx * step, corner[1] + dy * step))
        path += f"L{ends[0][0]} {ends[0][1]}Q{corner[0]} {corner[1]} {ends[1][0]} {ends[1][1]}"
    return f"{path}L{points[-1][0]} {points[-1][1]}"


def _data(kind: str, content: bytes) -> str:
    return f"data:{kind};base64,{base64.b64encode(content).decode()}"


def _style() -> str:
    faces = "".join(
        f'@font-face{{font-family:"Jakarta";font-weight:200 800;unicode-range:{characters};'
        f'src:url("{_data("font/woff2", (FONTS / name).read_bytes())}")}}'
        for name, characters in (
            ("plus-jakarta-sans-latin-ext-wght-normal.woff2", "U+0100-024F"),
            ("plus-jakarta-sans-latin-wght-normal.woff2", "U+0000-00FF"),
        )
    )
    return f"""{faces}
    *{{box-sizing:border-box}} body{{margin:0;background:#fff}}
    #picture{{position:relative;font:700 23px/1 "Jakarta";color:#2b1a3d}}
    #picture>*{{position:absolute}}
    .title{{display:flex;align-items:center;gap:12px;height:42px;white-space:nowrap}}
    .title b{{display:grid;place-items:center;width:42px;height:42px;border-radius:50%;
      background:#6a2c91;color:#fff}}
    .screen{{overflow:hidden;border-radius:28px}}
    .screen div{{background-repeat:no-repeat}}
    .screen div+div{{border-top:3px dashed #c3aedb}}
    .edge{{border:2px solid #cbb8de;border-radius:28px}}
    svg{{inset:0;overflow:visible;fill:none;stroke:{RED};stroke-width:5}}"""


def _screen_html(page: Page, screen: Screen, x: float, y: float) -> str:
    # The image is in pixels of the device, everything else in pixels of the page.
    scale = page.evaluate("devicePixelRatio")
    image_width = int.from_bytes(screen.image[16:20]) / scale
    image = _data("image/png", screen.image)
    strips = "".join(
        f'<div style="height:{part.height}px;background-origin:border-box;'
        f"background-image:url({image});background-size:{image_width}px auto;"
        f'background-position:{-screen.left}px {-part.top}px"></div>'
        for part in screen.parts
    )
    place = f"left:{x}px;top:{y}px;width:{screen.width}px;height:{screen.height}px"
    return f'<div class="screen" style="{place}">{strips}</div><div class="edge" style="{place}">'


def _draw(page: Page, body: str, width: float, height: float) -> bytes:
    """Show the picture on `page`, and return it as WebP."""
    page.set_viewport_size({"width": int(width), "height": int(height)})
    page.set_content(
        f'<style>{_style()}</style><div id="picture" style="width:{width}px;height:{height}px">'
        f"{body}</div>"
    )
    page.evaluate("document.fonts.ready")
    webp = page.evaluate(
        """async source => {
          const image = new Image();
          image.src = source;
          await image.decode();
          const canvas = document.createElement('canvas');
          canvas.width = image.width;
          canvas.height = image.height;
          canvas.getContext('2d').drawImage(image, 0, 0);
          return canvas.toDataURL('image/webp', 0.7);
        }""",
        _data("image/png", page.screenshot()),
    )
    kind, _, content = webp.partition(",")
    if kind != "data:image/webp;base64":
        raise RuntimeError(f"this browser cannot write WebP, only {kind}")
    return base64.b64decode(content)


def draw_steps(page: Page, screens: Sequence[Screen]) -> bytes:
    """Screens beside each other, each but the last with an arrow to the next one."""
    top = MARGIN + TITLE
    body, lines = "", ""
    for index, screen in enumerate(screens):
        x = MARGIN + index * (WIDTH + GAP)
        body += _screen_html(page, screen, x, top) + "</div>"
        body += (
            f'<div class="title" style="left:{x}px;top:{MARGIN - 8}px">'
            f"<b>{index + 1}</b>{escape(screen.title)}</div>"
        )
        if (frame := screen.frame) is not None:
            lines += (
                f'<rect x="{x + frame.left}" y="{top + frame.top}" rx="22" '
                f'width="{frame.right - frame.left}" height="{frame.bottom - frame.top}"/>'
            )
        if index + 1 < len(screens):
            way = [(x + across, top + down) for across, down in arrow_from(screen)]
            end_y = way[-1][1]
            if end_y > top + screen.height * 0.6:
                # From the bottom of one screen up to the middle of the next one.
                turn_x = x + WIDTH + GAP / 3
                way[-1] = (turn_x, end_y)
                end_y = top + screen.height * 0.45
                way.append((turn_x, end_y))
            tip = x + WIDTH + GAP - 1
            way.append((tip - 14, end_y))
            lines += (
                f'<path d="{_rounded(way)}"/><path fill="{RED}" stroke="none" '
                f'd="M{tip} {end_y}l-18 -10v20z"/>'
            )
    width = 2 * MARGIN + len(screens) * WIDTH + (len(screens) - 1) * GAP
    height = top + max(screen.height for screen in screens) + MARGIN
    svg = f'<svg width="{width}" height="{height}">{lines}</svg>'
    return _draw(page, body + svg, width, height)


def draw_parts(page: Page, screens: Sequence[Screen]) -> bytes:
    """One screen or part of it, or several under each other."""
    margin, body, y = 8, "", 8.0
    for screen in screens:
        body += _screen_html(page, screen, margin, y) + "</div>"
        y += screen.height + 2 * margin
    return _draw(page, body, max(screen.width for screen in screens) + 2 * margin, y - margin)
