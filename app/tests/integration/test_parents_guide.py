"""The Czech guide for parents says what the app says and calculates (issue #200).

Not among the unit tests: the mutation runs take all of those that import `domain`, and cannot
read files outside app/.
"""

import re
from pathlib import Path

import pytest

from domain.interest import RatePeriod, weekly_interest
from domain.matching import MatchingRule, MatchingTerms, assess_deposit
from domain.simulator import BalanceAfter, balance_after
from web.templatetags.bank import money

pytestmark = pytest.mark.docs

REPO_ROOT = Path(__file__).resolve().parents[3]
GUIDE = REPO_ROOT / "docs" / "pruvodce.md"
CATALOG = REPO_ROOT / "app/locale/cs/LC_MESSAGES/django.po"
MAX_PICTURE_BYTES = 200_000


@pytest.fixture
def guide() -> str:
    return GUIDE.read_text(encoding="utf-8")


def one_spaced(text: str) -> str:
    """With one kind of space, because amounts have some that do not break a line."""
    return " ".join(text.split())


def czech_texts() -> set[str]:
    """Every Czech text of the catalog; long ones are written there on several lines."""
    joined = CATALOG.read_text(encoding="utf-8").replace('"\n"', "")
    return {one_spaced(text) for text in re.findall(r'^msgstr(?:\[\d\])? "(.+)"$', joined, re.M)}


def test_loc_003_bold_texts_are_in_the_app(guide: str):
    texts = czech_texts()
    bold = [one_spaced(text) for text in re.findall(r"\*\*(.+?)\*\*", guide, re.DOTALL)]
    assert len(bold) > 10
    assert [text for text in bold if text not in texts] == []


def test_amounts_are_calculated_by_the_app(guide: str, czech: None):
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
    amounts = re.findall(r"(?<![\d,])\d{1,3}(?: \d{3})*(?:,\d+)? Kč", one_spaced(guide))
    assert set(amounts) == {one_spaced(money(halers)) for halers in inputs + results}


def test_pictures_are_small_and_described(guide: str):
    pictures = re.findall(r'<img src="([^"]+)"[^>]* alt="[^"]+">', guide)
    assert len(pictures) == guide.count("<img") > 1
    sizes = {name: (GUIDE.parent / name).stat().st_size for name in pictures}
    assert {name: size for name, size in sizes.items() if size >= MAX_PICTURE_BYTES} == {}


def test_readme_links_to_the_guide():
    assert "(docs/pruvodce.md)" in (REPO_ROOT / "README.md").read_text(encoding="utf-8")
