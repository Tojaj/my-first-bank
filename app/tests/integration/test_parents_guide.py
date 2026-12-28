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
from domain.simulator import BalanceAfter, balance_after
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

    inputs = [whole, part, coefficient, 100, start]
    results = [
        whole - part,
        bonus,
        part + bonus,
        first.interest_halers,
        second,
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


def test_both_guides_have_the_same_number_of_sections():
    sections = [len(re.findall(r"^## ", guide.text, re.M)) for guide in (CZECH, ENGLISH)]
    assert sections[0] == sections[1] > 5


def test_each_guide_links_to_the_other_at_the_top():
    for guide, other in ((CZECH, ENGLISH), (ENGLISH, CZECH)):
        assert f"]({other.file_name})" in guide.text.partition("\n# ")[0]


def test_readme_links_to_the_guide(guide: Guide):
    assert f"(docs/{guide.file_name})" in (REPO_ROOT / "README.md").read_text(encoding="utf-8")
