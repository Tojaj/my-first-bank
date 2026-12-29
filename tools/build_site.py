"""Build the project website from docs/, README.md and site/ (issue #261).

    make site     # the result is in build/site/

The files in docs/ stay the only source and are written for GitHub. This script copies them for
Zensical, which takes one language per project, so the site is built twice, as en/ and cs/. On the
way it changes what differs between the two:

- a link to a file that is a page of the site leads to that page, any other link to GitHub,
- lists get the deeper indentation that Zensical needs,
- the front matter of a decision record becomes a line under its title,
- the first line, which leads to the guide in the other language, is left out: the header has it.

A page in site/ takes a section of another file with `<!-- include: FILE.md#heading -->`, and the
list of all decision records with `<!-- decisions -->`.

Diagrams are drawn in the browser by Mermaid. The theme would fetch it from unpkg.com, so a pinned
copy is downloaded from the npm registry, checked and published with the site.
"""

import base64
import hashlib
import io
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import urlopen

REPO_ROOT = Path(__file__).resolve().parents[1]
SITE_URL = "https://tojaj.github.io/my-first-bank/"
GITHUB_URL = "https://github.com/Tojaj/my-first-bank"
LANGUAGES = {"en": "English", "cs": "Česky"}
ADR_DIR = "docs/adr"
# The major version must be the one that the theme of Zensical asks unpkg.com for.
MERMAID_VERSION = "12.4.1"
# "integrity" of https://registry.npmjs.org/mermaid/<version>, without the "sha512-".
MERMAID_SHA512 = (
    "8uCLCSeow+N6CrNzAB54lbNFipC1DOPXZeOTeSlfvJaNUohg0A9eebmJNxs4Ik/OyEDqmF2thvyCzkwkmNnTtg=="
)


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


def _project_page(source: str, name: str, description: str) -> Page:
    """A page about how the project is built; there is no Czech one."""
    return Page(source, "en", name, "site/cs/index.md", description)


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    match = re.match(r"---\n(.*?)\n---\n+", text, re.S)
    if not match:
        return {}, text
    lines = (line.partition(":") for line in match[1].splitlines())
    return {key: value.strip() for key, _, value in lines}, text[match.end() :]


def _records(root: Path) -> list[Path]:
    return sorted((root / ADR_DIR).glob("[0-9][0-9][0-9][0-9]-*.md"))


def decision_pages(root: Path) -> list[Page]:
    """One page for each decision record, also for a new one."""
    return [
        _project_page(
            f"{ADR_DIR}/{path.name}",
            path.name,
            f"Architecture decision record {path.name[:4]} of My First Bank.",
        )
        for path in _records(root)
    ]


def decision_list(root: Path) -> str:
    """The table of all decision records, with links as written in site/en/decisions.md."""
    rows = ["| Number | Decision | Status | Date |", "| --- | --- | --- | --- |"]
    for path in _records(root):
        head, body = _front_matter(path.read_text(encoding="utf-8"))
        title = re.search(r"^# (.+)$", body, re.M)
        if not title or not {"status", "date"} <= head.keys():
            raise SiteError(f"{path.name}: needs a title, a status and a date")
        link = f"[{title[1]}](../../{ADR_DIR}/{path.name})"
        rows.append(f"| {path.name[:4]} | {link} | {head['status']} | {head['date']} |")
    return "\n".join(rows)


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
    _project_page(
        "site/en/how-it-is-built.md",
        "how-it-is-built.md",
        "How My First Bank was designed and built.",
    ),
    _project_page(
        "ARCHITECTURE.md",
        "architecture.md",
        "How the code of My First Bank is organized and which rules keep it correct.",
    ),
    _project_page(
        "THREAT_MODEL.md",
        "threat-model.md",
        "What My First Bank protects, against whom, and what it does not protect against.",
    ),
    _project_page(
        "site/en/decisions.md",
        "decisions.md",
        "The architecture decision records of My First Bank.",
    ),
    *decision_pages(REPO_ROOT),
    _project_page(
        "docs/development-strategy.md",
        "development-strategy.md",
        "How AI agents build My First Bank, test first.",
    ),
    _project_page(
        "docs/engineering-environment.md",
        "engineering-environment.md",
        "The quality gates of the repository of My First Bank.",
    ),
)
BY_SOURCE = {page.source: page for page in PAGES}

FENCE = re.compile(r"^\s*```")
INCLUDE = re.compile(r"^<!-- include: (\S+?)#(\S+) -->$")
# Code stays as it is: the first alternative takes it before the links can match.
LINK = re.compile(
    r"(?P<code>`[^`]*`)|(?P<before>\]\(|\b(?:src|href|poster)=\")(?P<target>[^)\"\s]+)"
)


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


def change_links(text: str, source: str, page: Page, use_file: Callable[[str], None]) -> str:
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
        if path.endswith((".webp", ".png", ".svg", ".mp4")):
            use_file(path)
            return f"{match['before']}images/{posixpath.basename(path)}"
        kind = "tree" if (REPO_ROOT / path).is_dir() else "blob"
        return f"{match['before']}{GITHUB_URL}/{kind}/main/{path}{anchor}"

    return "\n".join(
        LINK.sub(change, line) if ordinary else line for line, ordinary in _outside_code(text)
    )


def page_text(page: Page, use_file: Callable[[str], None]) -> str:
    """The Markdown of a page for Zensical."""

    def convert(text: str, source: str) -> str:
        return deepen_lists(change_links(text, source, page, use_file))

    text = _without_first_line((REPO_ROOT / page.source).read_text(encoding="utf-8"))
    if page.source.startswith(f"{ADR_DIR}/"):
        head, text = _front_matter(text)
        line = f"_Status: {head['status']}, {head['date']}_"
        text = re.sub(r"^(# .+)$", rf"\1\n\n{line}", text, count=1, flags=re.M)
    text = text.replace("<!-- decisions -->", decision_list(REPO_ROOT))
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
    if any(line.startswith("```mermaid") for line in parts):
        head += ["mermaid: true"]
    if page.name == "index.md":
        head += ["hide: [navigation, toc, footer]"]
    return "\n".join(["---", *head, "---", "", *parts]) + "\n"


def _download(url: str) -> bytes:
    with urlopen(url, timeout=60) as response:  # noqa: S310 - a fixed https address
        return response.read()


def mermaid_files(cache: Path, download: Callable[[str], bytes] = _download) -> tuple[bytes, bytes]:
    """The script and the licence of the pinned Mermaid, from its package on the npm registry."""
    package = cache / f"mermaid-{MERMAID_VERSION}.tgz"
    url = f"https://registry.npmjs.org/mermaid/-/mermaid-{MERMAID_VERSION}.tgz"
    data = package.read_bytes() if package.is_file() else download(url)
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != MERMAID_SHA512:
        raise SiteError(f"{url}: what came, or {package}, is not the pinned package")
    cache.mkdir(parents=True, exist_ok=True)
    package.write_bytes(data)

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:

        def read(name: str) -> bytes:
            member = archive.extractfile(f"package/{name}")
            if member is None:
                raise SiteError(f"{url}: there is no {name} in it")
            return member.read()

        return read("dist/mermaid.min.js"), read("LICENSE")


def write_project(language: str, project: Path, mermaid: tuple[bytes, bytes]) -> None:
    """Write the sources of one language as a project of Zensical."""
    site = REPO_ROOT / "site"
    docs = project / "docs"
    (docs / "images").mkdir(parents=True)

    def use_file(path: str) -> None:
        shutil.copy(REPO_ROOT / path, docs / "images")

    for page in PAGES:
        if page.language == language:
            (docs / page.name).write_text(page_text(page, use_file), encoding="utf-8")
    shutil.copytree(REPO_ROOT / "docs/design/fonts", docs / "assets/fonts")
    shutil.copy(site / "site.css", docs / "assets")
    shutil.copy(site / "icon.svg", docs / "assets")
    shutil.copytree(site / "theme", project / "theme")
    if language == "en":
        (docs / "assets/mermaid.min.js").write_bytes(mermaid[0])
        (docs / "assets/mermaid.LICENSE.txt").write_bytes(mermaid[1])
    common = (site / "common.toml").read_text(encoding="utf-8")
    own = (site / language / "zensical.toml").read_text(encoding="utf-8")
    records = ", ".join(f'"{page.name}"' for page in decision_pages(REPO_ROOT))
    own = own.replace('"@decisions@"', records)
    config = f"{own}\n{common.replace('@language@', language)}"
    (project / "zensical.toml").write_text(config, encoding="utf-8")


class _Html(HTMLParser):
    """Addresses that a built page links to or loads, and the ids in it."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.links: list[str] = []
        self.loads: list[str] = []
        self.ids: set[str] = set()
        self.diagrams = False
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if "mermaid" in values.get("class", "").split():
            self.diagrams = True
        if "id" in values:
            self.ids.add(values["id"])
        if "href" in values:
            self.links.append(values["href"])
        if "src" in values:
            self.loads.append(values["src"])
        if "poster" in values:
            self.loads.append(values["poster"])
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
        if html.diagrams and not any(load.endswith("mermaid.min.js") for load in html.loads):
            problems.append(
                f"{name}: a diagram without the library, "
                "the theme would load it from another server"
            )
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
    mermaid = mermaid_files(work.parent)
    for language in LANGUAGES:
        project = work / language
        write_project(language, project, mermaid)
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
