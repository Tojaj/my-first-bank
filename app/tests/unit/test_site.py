"""The project website (issue #261): tools/build_site.py and its workflow, without Zensical."""

import base64
import hashlib
import importlib
import io
import re
import sys
import tarfile
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

build_site = importlib.import_module("build_site")

GUIDE = build_site.BY_SOURCE["docs/parents-guide.md"]
RUNBOOK = build_site.BY_SOURCE["docs/runbook.md"]
GITHUB = "https://github.com/Tojaj/my-first-bank"


def _change(text: str, page=GUIDE) -> str:
    return build_site.change_links(text, page.source, page, lambda path: None)


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        ("[x](runbook.md)", "[x](runbook.md)"),
        ("[x](runbook.md#back-up)", "[x](runbook.md#back-up)"),
        ("[x](../site/en/install.md)", "[x](install.md)"),
        ("[x](#how-it-works)", "[x](#how-it-works)"),
        ("[x](https://example.org/a.md)", "[x](https://example.org/a.md)"),
        ("[x](pruvodce.md#záloha)", f"[x]({build_site.SITE_URL}cs/pruvodce/#záloha)"),
        ("[x](../SECURITY.md)", f"[x]({GITHUB}/blob/main/SECURITY.md)"),
        ("[x](../GLOSSARY.md#terms)", f"[x]({GITHUB}/blob/main/GLOSSARY.md#terms)"),
        ("[x](../deploy)", f"[x]({GITHUB}/tree/main/deploy)"),
        ("`[x](missing.md)`", "`[x](missing.md)`"),
        ("```\n[x](missing.md)\n```", "```\n[x](missing.md)\n```"),
    ],
)
def test_links_lead_to_the_site_or_to_github(link: str, expected: str):
    assert _change(link) == expected


def test_a_picture_is_taken_into_the_site():
    used: list[str] = []
    text = '<img src="images/header-en.webp" alt="x">'
    assert build_site.change_links(text, GUIDE.source, GUIDE, used.append) == text
    assert used == ["docs/images/header-en.webp"]


def test_a_video_and_its_first_picture_are_taken_into_the_site():
    used: list[str] = []
    page = build_site.BY_SOURCE["site/en/index.md"]
    text = '<video src="../../docs/video/demo-en.mp4" poster="../../docs/video/poster-en.webp">'
    changed = build_site.change_links(text, page.source, page, used.append)
    assert changed == '<video src="images/demo-en.mp4" poster="images/poster-en.webp">'
    assert used == ["docs/video/demo-en.mp4", "docs/video/poster-en.webp"]


@pytest.mark.parametrize("target", ["missing.md", "images/missing.webp", "../../outside.md"])
def test_a_link_to_a_missing_file_stops_the_build(target: str):
    with pytest.raises(build_site.SiteError, match="does not exist"):
        _change(f"[x]({target})")


def test_steps_keep_their_code_and_lists():
    text = "1. One:\n\n   ```sh\n   a\n     b\n   ```\n\n2. Two:\n   - x\n\nAfter\n\n   text"
    assert build_site.deepen_lists(text) == (
        "1. One:\n\n    ```sh\n    a\n      b\n    ```\n\n2. Two:\n    - x\n\nAfter\n\n   text"
    )


def test_a_section_ends_at_the_next_heading_and_not_at_a_comment_in_code():
    text = "# T\n\n## Try it\n\n```sh\n# note\n```\n\n### More\n\n## Next\n\nno"
    assert build_site.section(text, "try-it") == "## Try it\n\n```sh\n# note\n```\n\n### More"
    with pytest.raises(build_site.SiteError, match="no section #gone"):
        build_site.section(text, "gone")


@pytest.mark.docs
@pytest.mark.parametrize("page", build_site.PAGES, ids=lambda page: page.source)
def test_every_page_can_be_made_from_its_source(page):
    text = build_site.page_text(page, lambda path: None)
    assert "<!-- include" not in text
    assert re.search(r"^# ", text, re.M)
    assert 'alternate_link: "../' in text


@pytest.mark.docs
def test_home_pages_take_the_introduction_of_the_guides():
    for home, guide, heading in (
        ("site/en/index.md", "docs/parents-guide.md", "why-a-family-bank"),
        ("site/cs/index.md", "docs/pruvodce.md", "proč-mít-doma-banku"),
    ):
        text = (REPO_ROOT / guide).read_text(encoding="utf-8")
        introduction = build_site.section(text, heading)
        assert introduction in build_site.page_text(build_site.BY_SOURCE[home], lambda path: None)


def _write(root: Path, **pages: str) -> None:
    for name, html in pages.items():
        path = root / name / "index.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")


def test_the_finished_site_may_link_between_its_languages_and_to_other_sites(tmp_path: Path):
    _write(
        tmp_path,
        en=f'<a href="../cs/#%C3%BArok">x</a><a href="{build_site.SITE_URL}cs/">x</a>'
        '<a href="https://example.org/">x</a>',
        cs='<h2 id="úrok">x</h2>',
    )
    assert build_site.check_built(tmp_path) == []


@pytest.mark.parametrize(
    ("html", "problem"),
    [
        ('<a href="../de/">x</a>', "leads to no page"),
        (f'<a href="{build_site.SITE_URL}cs/gone/">x</a>', "leads to no page"),
        ('<a href="../cs/#gone">x</a>', "leads to no heading"),
        ('<img src="gone.webp">', "leads to no page"),
        ('<video poster="gone.webp"></video>', "leads to no page"),
        ('<script src="https://example.org/x.js"></script>', "from another server"),
        ('<link rel="stylesheet" href="https://example.org/x.css">', "from another server"),
    ],
)
def test_a_broken_link_or_a_foreign_file_fails_the_finished_site(
    tmp_path: Path, html: str, problem: str
):
    _write(tmp_path, en=html, cs="")
    assert [problem in found for found in build_site.check_built(tmp_path)] == [True]


@pytest.mark.parametrize("language", ["en", "cs"])
def test_the_theme_asks_no_other_server(language: str):
    site = REPO_ROOT / "site"
    own = (site / language / "zensical.toml").read_text(encoding="utf-8")
    config = tomllib.loads(own + (site / "common.toml").read_text(encoding="utf-8"))["project"]
    assert config["theme"]["font"] is False
    # With it the theme asks the API of GitHub for the numbers of stars and forks.
    assert "repo_url" not in config
    assert "https://" not in (site / "site.css").read_text(encoding="utf-8")


def test_zensical_is_pinned_in_a_group_of_its_own():
    project = tomllib.loads((REPO_ROOT / "app/pyproject.toml").read_text(encoding="utf-8"))
    assert re.fullmatch(r"zensical==[\d.]+", project["dependency-groups"]["site"][0])
    others = [project["project"]["dependencies"], project["dependency-groups"]["dev"]]
    assert not [item for group in others for item in group if "zensical" in item]


WORKFLOW = (REPO_ROOT / ".github/workflows/docs.yaml").read_text(encoding="utf-8")


def _job(name: str) -> str:
    match = re.search(rf"^  {name}:\n(?:(?:    .*)?\n)+", WORKFLOW, re.M)
    assert match, f"docs.yaml has no job {name!r}"
    return match.group(0)


def test_workflow_pins_its_actions():
    uses = re.findall(r"uses: (.+)", WORKFLOW)
    assert uses
    assert all(re.fullmatch(r"\S+@[0-9a-f]{40} # v\d+\.\d+\.\d+", item) for item in uses)


def test_only_the_deployment_may_write():
    assert re.search(r"^permissions: \{\}$", WORKFLOW, re.M)
    assert re.findall(r"^ +([a-z-]+): write", WORKFLOW, re.M) == ["pages", "id-token"]
    assert re.findall(r"^ +([a-z-]+): write", _job("deploy"), re.M) == ["pages", "id-token"]


def test_only_main_is_deployed():
    condition = "if: github.event_name != 'pull_request' && github.ref == 'refs/heads/main'"
    assert f"    {condition}\n" in _job("deploy")
    assert "deploy-pages" not in _job("build")
    assert "    needs: build\n" in _job("deploy")


# "How it is built" (issue #262)


def _record(root: Path, name: str, title: str) -> None:
    path = root / "docs/adr" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text = f"---\nstatus: accepted\ndate: 2027-01-02\n---\n\n# {title}\n\nWhy.\n"
    path.write_text(text, encoding="utf-8")


def test_a_new_decision_record_gets_a_page_and_a_line_in_the_list(tmp_path: Path):
    _record(tmp_path, "0001-first.md", "First")
    _record(tmp_path, "0002-second.md", "Second")
    pages = build_site.decision_pages(tmp_path)
    assert [page.name for page in pages] == ["0001-first.md", "0002-second.md"]
    assert build_site.decision_list(tmp_path).splitlines()[-1] == (
        "| 0002 | [Second](../../docs/adr/0002-second.md) | accepted | 2027-01-02 |"
    )


@pytest.mark.docs
def test_every_decision_record_is_listed_and_in_the_menu(tmp_path: Path):
    names = sorted(path.name for path in (REPO_ROOT / "docs/adr").glob("[0-9]*.md"))
    listed = build_site.page_text(build_site.BY_SOURCE["site/en/decisions.md"], lambda path: None)
    build_site.write_project("en", tmp_path, mermaid=(b"js", b"license"))
    config = (tmp_path / "zensical.toml").read_text(encoding="utf-8")
    nav = str(tomllib.loads(config)["project"]["nav"])
    for name in names:
        assert f"]({name})" in listed
        assert name in nav


@pytest.mark.docs
def test_a_decision_record_shows_its_status_instead_of_its_front_matter():
    page = build_site.BY_SOURCE["docs/adr/0001-english-spec-czech-ui.md"]
    text = build_site.page_text(page, lambda path: None)
    assert "\nstatus:" not in text
    assert "UI language is Czech\n\n_Status: accepted, 2026-12-21_\n" in text


@pytest.mark.docs
def test_how_it_is_built_is_last_in_the_menu_and_only_in_english():
    nav = {}
    for language in ("en", "cs"):
        text = (REPO_ROOT / "site" / language / "zensical.toml").read_text(encoding="utf-8")
        nav[language] = tomllib.loads(text)["project"]["nav"]
    assert list(nav["en"][-1]) == ["How it is built"]
    assert "How it is built" not in str(nav["cs"])
    home = (REPO_ROOT / "site/en/index.md").read_text(encoding="utf-8")
    assert home.count("how-it-is-built.md") == 1
    assert "how-it-is-built.md" in home.rstrip().splitlines()[-3]


def test_the_files_about_the_project_are_pages_and_the_specification_is_not():
    for source in (
        "ARCHITECTURE.md",
        "THREAT_MODEL.md",
        "docs/development-strategy.md",
        "docs/engineering-environment.md",
    ):
        assert build_site.BY_SOURCE[source].language == "en"
    assert not [page for page in build_site.PAGES if page.source.startswith("web-spec")]


def test_a_change_of_any_source_of_a_page_runs_the_workflow():
    paths = re.findall(r"^      - (\S+)$", WORKFLOW.split("push:")[0], re.M)
    for page in build_site.PAGES:
        assert any(
            page.source == path or (path.endswith("/**") and page.source.startswith(path[:-2]))
            for path in paths
        ), page.source


@pytest.mark.docs
def test_only_a_page_with_a_diagram_asks_for_the_library():
    for source, wanted in (("ARCHITECTURE.md", True), ("THREAT_MODEL.md", False)):
        text = build_site.page_text(build_site.BY_SOURCE[source], lambda path: None)
        assert ("\nmermaid: true\n" in text) is wanted


def test_a_diagram_without_the_library_fails_the_finished_site(tmp_path: Path):
    _write(tmp_path, en='<pre class="mermaid"><code>x</code></pre>', cs="")
    problems = build_site.check_built(tmp_path)
    assert len(problems) == 1
    assert "the theme would load it from another server" in problems[0]


def _package(script: bytes) -> bytes:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, content in (("dist/mermaid.min.js", script), ("LICENSE", b"MIT")):
            member = tarfile.TarInfo(f"package/{name}")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return data.getvalue()


def test_the_library_is_downloaded_once_and_only_if_it_is_the_pinned_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    package = _package(b"js")
    calls: list[str] = []

    def download(url: str) -> bytes:
        calls.append(url)
        return package

    digest = base64.b64encode(hashlib.sha512(package).digest()).decode()
    monkeypatch.setattr(build_site, "MERMAID_SHA512", digest)
    assert build_site.mermaid_files(tmp_path, download) == (b"js", b"MIT")
    assert build_site.mermaid_files(tmp_path, download) == (b"js", b"MIT")
    assert len(calls) == 1

    monkeypatch.setattr(build_site, "MERMAID_SHA512", "other")
    with pytest.raises(build_site.SiteError, match="is not the pinned package"):
        build_site.mermaid_files(tmp_path, download)
