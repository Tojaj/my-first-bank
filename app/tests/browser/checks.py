"""What only a browser can tell about the page that it shows. Each returns what is wrong."""

import re
from functools import cache
from pathlib import Path

from playwright.sync_api import Page

CATALOG = Path(__file__).parents[2] / "locale/cs/LC_MESSAGES/django.po"

# Menus and closed parts are pages too: their content must fit and be large enough.
OPEN_EVERYTHING = """() => {
  for (const details of document.querySelectorAll('details')) details.open = true;
}"""

_WIDER = """() => {
  const width = document.documentElement.clientWidth;
  const found = [];
  if (document.documentElement.scrollWidth > width)
    found.push(`the page is ${document.documentElement.scrollWidth} px wide`);
  const name = e => e.tagName.toLowerCase() + (e.getAttribute('class') ?
    '.' + e.getAttribute('class').trim().split(/\\s+/).join('.') : '') +
    ` "${e.textContent.trim().replace(/\\s+/g, ' ').slice(0, 40)}"`;
  for (const element of document.body.querySelectorAll('*')) {
    // Text for a screen reader only, and the inside of a drawing, which its box cuts off.
    if (element.closest('.sr') || element.ownerSVGElement) continue;
    if (!element.checkVisibility({visibilityProperty: true})) continue;
    const box = element.getBoundingClientRect();
    if (box.width && (box.right > width + 0.5 || box.left < -0.5))
      found.push(`${name(element)} reaches from ${Math.round(box.left)} to ` +
        `${Math.round(box.right)} of ${width} px`);
    // A box that scrolls or cuts off sideways hides a part of the page.
    const overflow = getComputedStyle(element).overflowX;
    if (overflow !== 'visible' && !['INPUT', 'SELECT', 'TEXTAREA', 'PROGRESS']
        .includes(element.tagName) && element.scrollWidth > element.clientWidth + 1)
      found.push(`${name(element)} hides ${element.scrollWidth - element.clientWidth} px`);
  }
  return found.slice(0, 5);
}"""

_TARGETS = """() => {
  const found = [];
  const selector = 'a[href], button, input, select, textarea, summary';
  for (let element of document.querySelectorAll(selector)) {
    if (element.type === 'hidden' || !element.checkVisibility({visibilityProperty: true}))
      continue;
    // A link inside a sentence has the height of its line.
    if (element.tagName === 'A' && [...element.parentElement.childNodes].some(
        node => node.nodeType === Node.TEXT_NODE && node.textContent.trim())) continue;
    if (element.type === 'checkbox' || element.type === 'radio')
      element = element.closest('label') || element;
    const height = element.getBoundingClientRect().height;
    if (height < 47.5)
      found.push(`${element.tagName.toLowerCase()} "${(element.textContent || element.name)
        .trim().replace(/\\s+/g, ' ').slice(0, 40)}" is ${height.toFixed(1)} px high`);
  }
  return found;
}"""

_CONTRAST = """() => {
  const parse = text => {
    const parts = text.match(/[\\d.]+/g).map(Number);
    const scale = text.startsWith('color(srgb') ? 255 : 1;
    return [parts[0] * scale, parts[1] * scale, parts[2] * scale, parts[3] ?? 1];
  };
  const over = (top, bottom) => [0, 1, 2].map(i => top[i] * top[3] + bottom[i] * (1 - top[3]));
  const luminance = color => {
    const [r, g, b] = color.map(value => {
      const part = value / 255;
      return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const ratio = (a, b) => {
    const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (high + 0.05) / (low + 0.05);
  };
  // Every color that can be behind the element; a gradient gives each of its colors.
  const behind = element => {
    const chain = [];
    for (let e = element; e; e = e.parentElement) chain.unshift(e);
    let colors = [[255, 255, 255]];
    for (const e of chain) {
      const style = getComputedStyle(e);
      const solid = parse(style.backgroundColor);
      if (solid[3] > 0) colors = colors.map(color => over(solid, color));
      if (style.backgroundImage.includes('gradient')) {
        const stops = style.backgroundImage.match(/(rgba?|color)\\([^)]*\\)/g).map(parse);
        colors = colors.flatMap(color => stops.map(stop => over(stop, color)));
      }
      colors = [...new Map(colors.map(c => [c.map(Math.round).join(), c])).values()];
    }
    return colors;
  };
  const found = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const element = walker.currentNode.parentElement;
    const text = walker.currentNode.textContent.trim();
    if (!text || element.closest('.sr, option, :disabled, script, style')) continue;
    if (!element.checkVisibility({visibilityProperty: true, opacityProperty: true})) continue;
    const style = getComputedStyle(element);
    const color = parse(element.ownerSVGElement ? style.fill : style.color);
    const worst = Math.min(...behind(element).map(back => ratio(over(color, back), back)));
    if (worst < 4.5) found.push(`"${text.slice(0, 40)}" has ${worst.toFixed(2)}:1`);
  }
  return found;
}"""


def wider_than_the_page(page: Page) -> list[str]:
    page.evaluate(OPEN_EVERYTHING)
    found = page.evaluate(_WIDER)
    for menu in page.locator("[popover]").all():
        menu.evaluate("element => element.showPopover()")
        found += page.evaluate(_WIDER)
        menu.evaluate("element => element.hidePopover()")
    return found


def small_targets(page: Page) -> list[str]:
    page.evaluate(OPEN_EVERYTHING)
    found = page.evaluate(_TARGETS)
    for menu in page.locator("[popover]").all():
        menu.evaluate("element => element.showPopover()")
        found += page.evaluate(_TARGETS)
        menu.evaluate("element => element.hidePopover()")
    return found


def low_contrast(page: Page) -> list[str]:
    page.evaluate(OPEN_EVERYTHING)
    found = page.evaluate(_CONTRAST)
    for menu in page.locator("[popover]").all():
        menu.evaluate("element => element.showPopover()")
        found += page.evaluate(_CONTRAST)
        menu.evaluate("element => element.hidePopover()")
    return found


_PERIOD_LABELS = """() => {
  const found = [];
  for (const table of document.querySelectorAll('table')) {
    const headings = [...table.querySelectorAll('thead th')].slice(1)
      .map(cell => cell.textContent.trim());
    for (const row of table.querySelectorAll('tbody tr')) {
      const labels = [...row.querySelectorAll('td[data-label]')]
        .map(cell => cell.dataset.label);
      if (labels.join() !== headings.join())
        found.push(`a row is labeled "${labels}" under the headings "${headings}"`);
    }
  }
  return found;
}"""


def wrong_period_labels(page: Page) -> list[str]:
    """On a phone, each amount of a table carries the heading of its column as a label."""
    return page.evaluate(_PERIOD_LABELS)


# What a screen reader announces as something to use or as a measure.
_NAMED_ROLES = {
    "button",
    "link",
    "textbox",
    "searchbox",
    "spinbutton",
    "combobox",
    "listbox",
    "checkbox",
    "radio",
    "progressbar",
    "meter",
    "image",
    "DisclosureTriangle",
    "Date",
    "InputTime",
}


def without_name(page: Page) -> list[str]:
    page.evaluate(OPEN_EVERYTHING)
    found = _nameless(page)
    for menu in page.locator("[popover]").all():
        menu.evaluate("element => element.showPopover()")
        found += _nameless(page)
        menu.evaluate("element => element.hidePopover()")
    return found


def _nameless(page: Page) -> list[str]:
    session = page.context.new_cdp_session(page)
    nodes = session.send("Accessibility.getFullAXTree")["nodes"]
    found = []
    for node in nodes:
        role = node.get("role", {}).get("value")
        if node.get("ignored") or role not in _NAMED_ROLES:
            continue
        if not str(node.get("name", {}).get("value", "")).strip():
            shown = session.send("DOM.describeNode", {"backendNodeId": node["backendDOMNodeId"]})
            found.append(f"{role} without a name: {shown['node'].get('attributes')}")
    session.detach()
    return found


# What the family typed in the banks of these tests, and the name of Czech in the switch.
_NOT_ENGLISH_ON_PURPOSE = {
    "čeština", "hrad", "kolo", "staré", "nález", "kapesné", "nejneobhospodařovávatelnější", "nová",
}  # fmt: skip

_WORD = re.compile(r"[^\W\d_]+")

# A time zone of the list; "Antarctica/South_Pole" happens to hold a Czech word.
_ZONE = re.compile(r"[A-Za-z]+(/[\w+-]+)+")

# Everything that is written in the page, also what is closed or only for a screen reader.
_WRITTEN = """() => {
  const found = [document.title];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) found.push(walker.currentNode.textContent);
  for (const element of document.querySelectorAll('*'))
    for (const name of ['aria-label', 'title', 'alt', 'placeholder', 'data-label'])
      if (element.hasAttribute(name)) found.push(element.getAttribute(name));
  return found;
}"""


@cache
def _czech_words() -> frozenset[str]:
    """The words of the Czech translations that no English text has."""
    english, czech = set[str](), set[str]()
    target = english
    # Up to the first empty line is the header of the catalog, which is not text of the app.
    for line in CATALOG.read_text().partition("\n\n")[2].splitlines():
        if line.startswith("msg"):
            target = czech if line.startswith("msgstr") else english
        if not line.startswith("#"):
            target.update(_words(line.partition('"')[2]))
    return frozenset(czech - english)


def _words(text: str) -> list[str]:
    return [word.lower() for word in _WORD.findall(text)]


def czech_text(page: Page) -> list[str]:
    """The Czech words on a page that should be English, with the text around them."""
    found = []
    for text in page.evaluate(_WRITTEN):
        if _ZONE.fullmatch(text.strip()):
            continue
        for word in _words(text):
            czech = word in _czech_words() or (not word.isascii() and word != "kč")
            if czech and word not in _NOT_ENGLISH_ON_PURPOSE:
                found.append(f'"{word}" in "{" ".join(text.split())[:80]}"')
    return found
