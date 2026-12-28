"""Build the project website from docs/, README.md and site/ (issue #261).

    make site     # the result is in build/site/

The files in docs/ stay the only source and are written for GitHub. This script copies them for
Zensical, which takes one language per project, so the site is built twice, as en/ and cs/. On the
way it changes what differs between the two:

- a link to a file that is a page of the site leads to that page, any other link to GitHub,
- lists get the deeper indentation that Zensical needs,
- the first line, which leads to the guide in the other language, is left out: the header has it.

A page in site/ takes a section of another file with `<!-- include: FILE.md#heading -->`.
"""

import posixpath
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
SITE_URL = "https://tojaj.github.io/my-first-bank/"
GITHUB_URL = "https://github.com/Tojaj/my-first-bank"
LANGUAGES = {"en": "English", "cs": "Česky"}


class SiteError(Exception):
    """The site cannot be built from its sources; the message says why."""


@dataclass(frozen=True)
class Page:
    source: str  # from the root of the repository
    language: str
    name: str  # file name in the project of Zensical
    other: str  # source of the page that the link to the other language opens
    description: str

    @property
    def address(self) -> str:
        """From the root of the site."""
        name = self.name.removesuffix(".md")
        return f"{self.language}/" if name == "index" else f"{self.language}/{name}/"


PAGES = (
    Page(
        "site/en/index.md",
        "en",
        "index.md",
        "site/cs/index.md",
        "An app for your home, where children save money and their parents pay them interest.",
    ),
    Page(
        "docs/parents-guide.md",
        "en",
        "parents-guide.md",
        "docs/pruvodce.md",
        "How to set up a family bank and use it with your child.",
    ),
    Page(
        "site/en/install.md",
        "en",
        "install.md",
        "site/cs/index.md",
        "How to try My First Bank on your computer and install it on a home server.",
    ),
    Page(
        "docs/runbook.md",
        "en",
        "runbook.md",
        "site/cs/index.md",
        "Install, update, back up and repair My First Bank on a home server.",
    ),
    Page(
        "site/cs/index.md",
        "cs",
        "index.md",
        "site/en/index.md",
        "Domácí aplikace, ve které si děti spoří a rodiče jim z úspor platí úrok.",
    ),
    Page(
        "docs/pruvodce.md",
        "cs",
        "pruvodce.md",
        "docs/parents-guide.md",
        "Jak založit rodinnou banku a používat ji s dítětem.",
    ),
)
BY_SOURCE = {page.source: page for page in PAGES}

FENCE = re.compile(r"^\s*```")
INCLUDE = re.compile(r"^<!-- include: (\S+?)#(\S+) -->$")
# Code stays as it is: the first alternative takes it before the links can match.
LINK = re.compile(r"(?P<code>`[^`]*`)|(?P<before>\]\(|\b(?:src|href)=\")(?P<target>[^)\"\s]+)")


def _outside_code(text: str) -> Iterable[tuple[str, bool]]:
    """Lines of `text`, and whether each is ordinary text rather than a block of code."""
    code = False
    for line in text.splitlines():
        fence = bool(FENCE.match(line))
        yield line, not code and not fence
        code ^= fence


def slug(heading: str) -> str:
    """The address of a heading, as GitHub makes it."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def section(text: str, wanted: str) -> str:
    """The second-level section with the address `wanted`, with its heading."""
    found: list[str] = []
    inside = False
    for line, ordinary in _outside_code(text):
        if ordinary and re.match(r"##? ", line):
            inside = slug(line.lstrip("#")) == wanted
        if inside:
            found.append(line)
    if not found:
        raise SiteError(f"there is no section #{wanted} to include")
    return "\n".join(found).strip()


def deepen_lists(text: str) -> str:
    """Indent what belongs to a numbered item by four spaces; GitHub is content with three."""
    lines: list[str] = []
    in_item = False
    for line, ordinary in _outside_code(text):
        if ordinary and line and not line.startswith("   "):
            in_item = bool(re.match(r"\d\. ", line))
        lines.append(f" {line}" if in_item and line.startswith("   ") else line)
    return "\n".join(lines)


def _without_first_line(text: str) -> str:
    return re.sub(r"\A_.*_\n+(?=# )", "", text)


def change_links(text: str, source: str, page: Page, use_image: Callable[[str], None]) -> str:
    """Point the links of a text from the file `source` to where they lead from `page`."""

    def change(match: re.Match[str]) -> str:
        target = match["target"]
        if match["code"] or urlsplit(target).scheme or target.startswith("#"):
            return match[0]
        path, _, anchor = target.partition("#")
        anchor = f"#{anchor}" if anchor else ""
        path = posixpath.normpath(posixpath.join(posixpath.dirname(source), unquote(path)))
        if path.startswith("..") or not (REPO_ROOT / path).exists():
            raise SiteError(f"{source}: the link {target} leads to a file that does not exist")
        if linked := BY_SOURCE.get(path):
            if linked.language == page.language:
                return f"{match['before']}{linked.name}{anchor}"
            return f"{match['before']}{SITE_URL}{linked.address}{anchor}"
        if path.endswith((".webp", ".png", ".svg")):
            use_image(path)
            return f"{match['before']}images/{posixpath.basename(path)}"
        kind = "tree" if (REPO_ROOT / path).is_dir() else "blob"
        return f"{match['before']}{GITHUB_URL}/{kind}/main/{path}{anchor}"

    return "\n".join(
        LINK.sub(change, line) if ordinary else line for line, ordinary in _outside_code(text)
    )


def page_text(page: Page, use_image: Callable[[str], None]) -> str:
    """The Markdown of a page for Zensical."""

    def convert(text: str, source: str) -> str:
        return deepen_lists(change_links(text, source, page, use_image))

    text = _without_first_line((REPO_ROOT / page.source).read_text(encoding="utf-8"))
    parts: list[str] = []
    for line in convert(text, page.source).splitlines():
        if include := INCLUDE.match(line):
            source = posixpath.normpath(posixpath.join(posixpath.dirname(page.source), include[1]))
            other = (REPO_ROOT / source).read_text(encoding="utf-8")
            line = convert(section(other, include[2]), source)
        parts.append(line)

    other = BY_SOURCE[page.other]
    front_matter = {
        "description": page.description,
        "alternate_language": other.language,
        "alternate_name": LANGUAGES[other.language],
        "alternate_link": posixpath.relpath(other.address, page.address) + "/",
    }
    head = [f'{key}: "{value}"' for key, value in front_matter.items()]
    if page.name == "index.md":
        head += ["hide: [navigation, toc, footer]"]
    return "\n".join(["---", *head, "---", "", *parts]) + "\n"


def write_project(language: str, project: Path) -> None:
    """Write the sources of one language as a project of Zensical."""
    site = REPO_ROOT / "site"
    docs = project / "docs"
    (docs / "images").mkdir(parents=True)

    def use_image(path: str) -> None:
        shutil.copy(REPO_ROOT / path, docs / "images")

    for page in PAGES:
        if page.language == language:
            (docs / page.name).write_text(page_text(page, use_image), encoding="utf-8")
    shutil.copytree(REPO_ROOT / "docs/design/fonts", docs / "assets/fonts")
    shutil.copy(site / "site.css", docs / "assets")
    shutil.copy(site / "icon.svg", docs / "assets")
    shutil.copytree(site / "theme", project / "theme")
    common = (site / "common.toml").read_text(encoding="utf-8")
    own = (site / language / "zensical.toml").read_text(encoding="utf-8")
    config = f"{own}\n{common.replace('@language@', language)}"
    (project / "zensical.toml").write_text(config, encoding="utf-8")


class _Html(HTMLParser):
    """Addresses that a built page links to or loads, and the ids in it."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.links: list[str] = []
        self.loads: list[str] = []
        self.ids: set[str] = set()
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if "id" in values:
            self.ids.add(values["id"])
        if "href" in values:
            self.links.append(values["href"])
        if "src" in values:
            self.loads.append(values["src"])
        if tag == "link" and not {"canonical", "alternate"} & set(values.get("rel", "").split()):
            self.loads.append(values["href"])


def check_built(root: Path) -> list[str]:
    """Problems of the finished site, both languages together.

    The strict mode of Zensical sees neither the links between the languages nor plain HTML.
    """
    pages = {path: _Html(path.read_text(encoding="utf-8")) for path in sorted(root.rglob("*.html"))}
    problems: list[str] = []
    for path, html in pages.items():
        name = path.relative_to(root).as_posix()
        address = SITE_URL + name
        problems += [
            f"{name}: loads {load} from another server"
            for load in html.loads
            if not load.startswith("data:") and not urljoin(address, load).startswith(SITE_URL)
        ]
        for link in {*html.links, *html.loads}:
            url = urljoin(address, link)
            if not url.startswith(SITE_URL):
                continue
            parts = urlsplit(url)
            target = root / unquote(parts.path).removeprefix(urlsplit(SITE_URL).path)
            if target.is_dir():
                target /= "index.html"
            anchor = unquote(parts.fragment)
            if not target.is_file():
                problems.append(f"{name}: {link} leads to no page")
            elif anchor and target in pages and anchor not in pages[target].ids:
                problems.append(f"{name}: {link} leads to no heading")
    return sorted(problems)


def build(target: Path, work: Path) -> None:
    for directory in (target, work):
        shutil.rmtree(directory, ignore_errors=True)
    target.mkdir(parents=True)
    for language in LANGUAGES:
        project = work / language
        write_project(language, project)
        subprocess.run(
            [sys.executable, "-m", "zensical", "build", "--clean", "--strict"],
            cwd=project,
            check=True,
        )
        shutil.copytree(project / "site", target / language)
    for name in ("index.html", "404.html"):
        shutil.copy(REPO_ROOT / "site" / name, target)
    if problems := check_built(target):
        raise SiteError("\n".join(problems))


def main() -> int:
    build_dir = REPO_ROOT / "build"
    try:
        build(build_dir / "site", build_dir / "site-sources")
    except (SiteError, subprocess.CalledProcessError) as error:
        print(f"The site was not built:\n{error}", file=sys.stderr)
        return 1
    print("The site is in build/site/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
