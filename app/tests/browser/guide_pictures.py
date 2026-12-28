"""The pictures in the guides for parents, made by `make guide-pictures` (issue #259).

A sample family uses the real app on a fake clock, in English and in Czech with the same amounts.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import time

from playwright.sync_api import Page

from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.configuration import NewBank
from domain.deposits import DepositPart
from domain.interest import RatePeriod
from domain.matching import MatchingTerms
from domain.requests import FormKind
from domain.schedule import Schedule
from mfb import services
from persistence.models import Envelope, Profile
from persistence.request_tokens import issue_token
from tests.browser.conftest import NewContext, press, sign_in
from tests.browser.picture import WIDTH, Screen, draw_parts, draw_steps, take_part, take_screen
from tests.integration.test_settlement import WEEK
from tests.scenarios.family_bank import ZONE, prague


@dataclass(frozen=True)
class Family:
    """What is typed into the app and written into the pictures in one language."""

    language: str
    locale: str
    child: str
    castle: str
    camp: str
    home_title: str
    name_title: str
    child_title: str
    deposit_title: str
    amount_title: str
    check_title: str
    envelope_title: str
    menu_title: str


ENGLISH = Family(
    language="en",
    locale="en-GB",
    child="Annie",
    castle="Lego castle",
    camp="Summer camp",
    home_title="Home page",
    name_title="Child's name",
    child_title="The child's page",
    deposit_title="Enter a deposit",
    amount_title="Amount and envelopes",
    check_title="Check and save",
    envelope_title="The envelope's page",
    menu_title="More",
)
CZECH = Family(
    language="cs",
    locale="cs-CZ",
    child="Anička",
    castle="Lego hrad",
    camp="Letní tábor",
    home_title="Úvodní stránka",
    name_title="Jméno dítěte",
    child_title="Stránka dítěte",
    deposit_title="Zadat vklad",
    amount_title="Částka a obálky",
    check_title="Kontrola a uložení",
    envelope_title="Stránka obálky",
    menu_title="Další",
)
FAMILIES = (ENGLISH, CZECH)

# The names of the files, without the language.
PICTURES = (
    "interest-period",
    "new-child",
    "new-interest",
    "child-page",
    "deposit",
    "balance-chart",
    "envelope-menu",
    "simulator",
    "header",
)

FIRST_DAY = prague("2026-08-01", "10:00")
CASTLE_GOAL = 150_000
CAMP_GOAL = 300_000
# In halers, one deposit a week: into Savings, the castle and the camp.
DEPOSITS = (
    (10_000, 10_000, 20_000),
    (5_000, 5_000, 10_000),
    (0, 10_000, 10_000),
    (5_000, 0, 10_000),
    (0, 10_000, 15_000),
    (5_000, 5_000, 10_000),
    (5_000, 10_000, 10_000),
)
PERIOD = RatePeriod.WEEK
RATE_UNITS = 100


def _token(kind: FormKind, clock: FakeClock) -> str:
    return issue_token(kind, clock)


def _set_up_bank(clock: FakeClock) -> None:
    schedule = Schedule(ZONE, 7, time(18, 0))
    services.configuration.activate(
        _token(FormKind.ACTIVATE, clock),
        NewBank(schedule, PERIOD, RATE_UNITS),
        prague("2026-08-02", "18:00"),
    )


def _save_for_weeks(clock: FakeClock, family: Family) -> None:
    """Fill the child's envelopes. The interest of the last week is new to the parents."""
    child = Profile.objects.get().id
    savings = Envelope.objects.get().id
    castle, camp = (
        services.bank.create_envelope(
            _token(FormKind.CREATE_ENVELOPE, clock),
            child,
            EnvelopeSettings(name, goal_halers=goal),
        )
        for name, goal in ((family.castle, CASTLE_GOAL), (family.camp, CAMP_GOAL))
    )
    services.matching.create(
        _token(FormKind.CREATE_MATCHING, clock), castle, MatchingTerms(coefficient_hundredths=50)
    )
    for week, amounts in enumerate(DEPOSITS):
        clock.set(FIRST_DAY + week * WEEK)
        parts = [
            DepositPart(envelope, halers)
            for envelope, halers in zip((savings, castle, camp), amounts, strict=True)
            if halers
        ]
        summary = services.ledger.preview_deposit(child, sum(amounts), parts, "")
        services.ledger.deposit(
            _token(FormKind.DEPOSIT, clock),
            child,
            sum(amounts),
            parts,
            "",
            [line.line for line in summary],
        )
    last_seen = prague("2026-08-02", "18:00") + (len(DEPOSITS) - 2) * WEEK
    services.gateway.close_interest_banner(last_seen)
    clock.set(FIRST_DAY + len(DEPOSITS) * WEEK)


def _new_child(page: Page, family: Family) -> Iterator[Screen]:
    height, create = 600, "main a[href='/children/new']"
    page.goto("/")
    yield take_screen(page, height, family.home_title, press=create)
    press(page, create)
    page.fill("main [name=name]", family.child)
    save = "main form button.primary"
    yield take_screen(page, height, family.name_title, press=save)
    press(page, save)
    # Without the message that the child was saved.
    page.goto(f"/children/{Profile.objects.get().id}")
    yield take_screen(page, height, family.child_title)


def _deposit(page: Page, family: Family) -> Iterator[Screen]:
    """The example of the guides: 200 Kč, of which 150 Kč goes to the castle."""
    height, enter = 896, "main a.act[href$='/deposit']"
    page.goto(f"/children/{Profile.objects.get().id}")
    yield take_screen(page, height, family.deposit_title, press=enter)
    press(page, enter)
    page.fill("main [name=total]", "200")
    page.check("main [name=into][value=parts]")
    page.fill(f"main [name=part_{Envelope.objects.get(name=family.castle).id}]", "150")
    review = "main button[value=review]"
    yield take_screen(
        page, height, family.amount_title, press=review, start="main .field:has([name=total])"
    )
    press(page, review)
    # Not pressed: the other pictures show the bank without this deposit.
    yield take_screen(page, height, family.check_title, press="main button[value=confirm]")


def _envelope_menu(page: Page, family: Family) -> Iterator[Screen]:
    height, more = 760, "main button[popovertarget=more].act"
    page.goto(f"/envelopes/{Envelope.objects.get(name=family.castle).id}")
    yield take_screen(page, height, family.envelope_title, press=more)
    page.click(more)
    yield take_screen(page, height, family.menu_title)


def make_pictures(new_context: NewContext, clock: FakeClock, family: Family) -> dict[str, bytes]:
    """Every picture as WebP. Needs `server` without a bank, and the parent `eva`."""
    options = {"locale": family.locale, "device_scale_factor": 2, "reduced_motion": "reduce"}
    page = new_context(viewport={"width": WIDTH, "height": 844}, **options).new_page()
    canvas = new_context(**options).new_page()
    made: dict[str, bytes] = {}

    clock.set(FIRST_DAY)
    sign_in(page)
    page.goto("/bank/setup")
    made["interest-period"] = draw_parts(
        canvas, [take_part(page, "main .choices", "main .table", around=16)]
    )
    _set_up_bank(clock)
    made["new-child"] = draw_steps(canvas, list(_new_child(page, family)))

    _save_for_weeks(clock, family)
    # Weeks have passed, so the parent is signed out.
    sign_in(page)
    child = f"/children/{Profile.objects.get().id}"
    page.goto(child)
    made["new-interest"] = draw_parts(canvas, [take_part(page, ".new-interest", around=12)])
    press(page, ".new-interest button")
    page.goto(child)
    unlocked = take_part(page, "header")
    made["deposit"] = draw_steps(canvas, list(_deposit(page, family)))
    made["envelope-menu"] = draw_steps(canvas, list(_envelope_menu(page, family)))
    made["balance-chart"] = draw_parts(canvas, [take_part(page, "main .sheet:has(svg.chart)")])

    castle = Envelope.objects.get(name=family.castle).id
    page.goto(f"/envelopes/{castle}/simulator")
    page.fill("main [name=deposit]", "50")
    press(page, "main form button.primary")
    made["simulator"] = draw_parts(canvas, [take_part(page, "main form", "#result")])

    page.goto(child)
    press(page, "form[action='/lock'] button")
    page.goto(child)
    made["header"] = draw_parts(canvas, [take_part(page, "header"), unlocked])
    made["child-page"] = draw_parts(canvas, [take_part(page, "header", "main .cards", around=16)])
    return {name: made[name] for name in PICTURES}
