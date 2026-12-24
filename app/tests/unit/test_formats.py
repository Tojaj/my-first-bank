"""Czech display of amounts, rates and times (issue #148)."""

import pytest

from web.templatetags.bank import day, local_date, local_time, money, rate

pytestmark = pytest.mark.usefixtures("czech")

NB = "\u00a0"
PRAGUE = "Europe/Prague"
# 2026-07-19 16:00 and 2026-01-04 23:05, both UTC.
SUMMER = 1_784_476_800_000
WINTER = 1_767_567_900_000


@pytest.mark.parametrize(
    ("halers", "text"),
    [
        (0, "0 Kč"),
        (1, "0,01 Kč"),
        (50, "0,50 Kč"),
        (100, "1 Kč"),
        (100_050, "1 000,50 Kč"),
        (-4500, "-45 Kč"),
        (9_999_999_999, "99 999 999,99 Kč"),
    ],
)
def test_loc_006_money(halers: int, text: str) -> None:
    assert money(halers) == text.replace(" ", NB)


@pytest.mark.parametrize(
    ("units", "text"), [(20, "0,2 %"), (100, "1 %"), (125, "1,25 %"), (0, "0 %")]
)
def test_loc_006_rate(units: int, text: str) -> None:
    assert rate(units) == text.replace(" ", NB)


def test_loc_006_local_time() -> None:
    assert local_time(SUMMER, PRAGUE) == "19. července 2026 18:00"
    # Winter time, and already the next day in Prague.
    assert local_time(WINTER, PRAGUE) == "5. ledna 2026 0:05"


def test_loc_006_local_date() -> None:
    assert local_date(WINTER, PRAGUE) == "5. ledna 2026"
    assert local_date(WINTER, "UTC") == "4. ledna 2026"


def test_loc_006_day() -> None:
    from datetime import date

    assert day(date(2026, 7, 19)) == "19. července 2026"
