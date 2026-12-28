"""The guides for parents say what the app says and calculates (issues #200 and #242).

Not among the unit tests: the mutation runs take all of those that import `domain`, and cannot
read files outside app/.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from django.utils import translation

from domain.interest import RatePeriod, weekly_interest
from domain.matching import MatchingRule, MatchingTerms, assess_deposit
from domain.simulator import BalanceAfter, Reached, balance_after, weeks_to_goal
from web.templatetags.bank import money

pytestmark = pytest.mark.docs

REPO_ROOT = Path(__file__).resolve().parents[3]
CATALOG = REPO_ROOT / "app/locale/cs/LC_MESSAGES/django.po"
MAX_PICTURE_BYTES = 200_000


@dataclass(frozen=True)
class Guide:
    language: str
    file_name: str
    # The key of the texts in this language in the catalog.
    catalog_key: str
    # An amount as this language writes it.
    amount: str

    @property
    def path(self) -> Path:
        return REPO_ROOT / "docs" / self.file_name

    @property
    def text(self) -> str:
        return self.path.read_text(encoding="utf-8")

    @property
    def sections(self) -> list[str]:
        return re.split(r"^## ", self.text, flags=re.M)[1:]

    def section(self, number: int) -> str:
        return self.sections[number - 1]


CZECH = Guide(
    "cs", "pruvodce.md", r"msgstr(?:\[\d\])?", r"(?<![\d,])\d{1,3}(?: \d{3})*(?:,\d+)? Kč"
)
ENGLISH = Guide(
    "en", "parents-guide.md", r"msgid(?:_plural)?", r"(?<![\d.,])\d{1,3}(?:,\d{3})*(?:\.\d+)? Kč"
)


@pytest.fixture(params=[CZECH, ENGLISH], ids=lambda guide: guide.language)
def guide(request: pytest.FixtureRequest) -> Guide:
    return request.param


def one_spaced(text: str) -> str:
    """With one kind of space, because amounts have some that do not break a line."""
    return " ".join(text.split())


def texts_of_the_app(guide: Guide) -> set[str]:
    """Every text of the catalog in this language; long ones are there on several lines."""
    joined = CATALOG.read_text(encoding="utf-8").replace('"\n"', "")
    return {one_spaced(text) for text in re.findall(rf'^{guide.catalog_key} "(.+)"$', joined, re.M)}


def test_loc_003_bold_texts_are_in_the_app(guide: Guide):
    texts = texts_of_the_app(guide)
    bold = [one_spaced(text) for text in re.findall(r"\*\*(.+?)\*\*", guide.text, re.DOTALL)]
    assert len(bold) > 10
    assert [text for text in bold if text not in texts] == []


def test_amounts_are_calculated_by_the_app(guide: Guide):
    """Every amount on the page is either an input of an example or its result here."""
    whole, part, coefficient = 20_000, 15_000, 50
    rule = MatchingRule("rule", "envelope", MatchingTerms(coefficient), None, 0, None)
    bonus = assess_deposit(rule, part, 0).bonus_halers

    start, one_percent, week = 100_000, 100, RatePeriod.WEEK
    first = weekly_interest(start, one_percent, week, 0)
    second = weekly_interest(
        start + first.interest_halers, one_percent, week, first.carry_after
    ).interest_halers
    years = [balance_after(start, 0, one_percent, period, 52) for period in RatePeriod]

    # The picture of the simulator.
    saved, goal, weekly = 78_063, 150_000, 5_000
    reached = weeks_to_goal(saved, weekly, one_percent, week, goal)
    assert isinstance(reached, Reached)
    # In the text and in the description of the picture.
    weeks = re.findall(r"(\d+) (?:weeks|týdnů)", one_spaced(guide.section(7)))
    assert weeks == [str(reached.weeks)] * 2

    inputs = [whole, part, coefficient, 100, start, saved, goal, weekly]
    results = [
        whole - part,
        bonus,
        part + bonus,
        first.interest_halers,
        second,
        reached.balance_halers,
        *(year.balance_halers for year in years if isinstance(year, BalanceAfter)),
    ]
    amounts = re.findall(guide.amount, one_spaced(guide.text))
    with translation.override(guide.language):
        assert set(amounts) == {one_spaced(money(halers)) for halers in inputs + results}


def test_pictures_are_small_and_described(guide: Guide):
    pictures = re.findall(r'<img src="([^"]+)"[^>]* alt="[^"]+">', guide.text)
    assert len(pictures) == guide.text.count("<img") > 1
    sizes = {name: (guide.path.parent / name).stat().st_size for name in pictures}
    assert {name: size for name, size in sizes.items() if size >= MAX_PICTURE_BYTES} == {}


def pictures_by_section(guide: Guide) -> list[list[str]]:
    """The names of the pictures without the language, which must be that of the guide."""
    pattern = rf'<img src="images/([a-z-]+)-{guide.language}\.webp"'
    return [re.findall(pattern, section) for section in guide.sections]


def test_both_guides_have_the_same_pictures_in_the_same_sections():
    czech, english = pictures_by_section(CZECH), pictures_by_section(ENGLISH)
    assert czech == english
    assert len(czech) == 11
    # None is in another language or before the first section.
    for guide in (CZECH, ENGLISH):
        assert sum(map(len, czech)) == guide.text.count("<img")


def test_every_picture_made_for_the_guides_is_used(guide: Guide):
    made = {path.name for path in (REPO_ROOT / "docs/images").glob(f"*-{guide.language}.*")}
    used = re.findall(r'<img src="images/([^"]+)"', guide.text)
    assert sorted(used) == sorted(made)


def test_each_guide_links_to_the_other_at_the_top():
    for guide, other in ((CZECH, ENGLISH), (ENGLISH, CZECH)):
        assert f"]({other.file_name})" in guide.text.partition("\n# ")[0]


def test_readme_links_to_the_guide(guide: Guide):
    assert f"(docs/{guide.file_name})" in (REPO_ROOT / "README.md").read_text(encoding="utf-8")
