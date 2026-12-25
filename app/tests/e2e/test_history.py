"""The history of an envelope and of a child, and the chart of the balance (issue #152)."""

import re
from typing import Any

import pytest
from django.test import Client

from domain.ledger import CorrectionCategory, ItemType, MatchingReason
from persistence.models import CompletedCycleRow, Envelope, Item
from tests.e2e.test_bank_pages import child_url, envelope_url, main, without_look, words
from tests.integration.test_overview import post_many
from tests.integration.test_settlement import MINUTE, SUNDAY, WEEK, Bank
from web.templatetags.ledger import CORRECTION_CATEGORIES, ITEM_TYPES, MATCHING_REASONS

pytestmark = pytest.mark.django_db

HTMX = {"HX-Request": "true", "HX-Target": "history"}


def history_url(name: str) -> str:
    return f"{child_url(name)}/history"


def items(page: str) -> list[str]:
    """The words of each item of the history."""
    return [words(item) for item in re.findall(r'<li class="item">.*?</li>', page, re.S)]


def test_section_7_1_history_of_an_envelope(parent: Client):
    shown = items(main(parent.get(envelope_url("Hrad"))))
    assert len(shown) == Item.objects.filter(envelope__name="Hrad").count()
    assert "Own deposit July 12, 2026, 5:58 p.m. Envelope: Lego Kapesné" in shown[-1]
    assert "+8 Kč" in shown[-1]
    assert "The parent added 5 Kč, which was all that was left to add." in shown[-1]
    assert shown[-2].startswith("Matching bonus ")
    assert "+5 Kč" in shown[-2]


def test_section_7_1_history_of_a_child(parent: Client):
    assert f'href="{history_url("Eva")}"' in main(parent.get(child_url("Eva")))
    page = main(parent.get(history_url("Eva")))
    assert len(items(page)) == Item.objects.filter(child__name="Eva").count()
    assert f'href="{child_url("Eva")}"' in page
    lego = Envelope.objects.get(name="Hrad").id
    page = main(parent.get(f"{history_url('Eva')}?envelope={lego}&type=CORRECTION"))
    assert len(items(page)) == 2
    assert f'<option value="{lego}" selected>Hrad</option>' in page
    assert "Staré (archived)</option>" in page
    # The page of one envelope has no such filter.
    assert 'name="envelope"' not in main(parent.get(envelope_url("Hrad")))


def test_section_7_1_filter_of_type_and_note(parent: Client):
    url = envelope_url("Hrad")
    page = main(parent.get(f"{url}?type=INTEREST"))
    assert items(page)
    assert all(item.startswith("Interest ") and "+" in item for item in items(page))
    # Someone who filters sees by what; without a filter the form is closed.
    assert '<details class="filter" open>' in page
    assert '<details class="filter">' in main(parent.get(url))
    page = main(parent.get(url, {"text": " NÁLEZ "}))
    assert len(items(page)) == 1
    assert 'value=" NÁLEZ "' in page


def test_section_7_1_empty_filter_and_empty_history(parent: Client, czech: None):
    url = envelope_url("Hrad")
    page = main(parent.get(url, {"text": "nic takového"}))
    assert "V této filtraci nic není — smaž filtr." in re.sub("<[^>]*>", "", page)
    assert f'<a href="{url}">smaž filtr</a>' in page
    assert not items(page)
    page = main(parent.get(history_url("Jan")))
    assert "Zatím žádné pohyby" in page
    assert "smaž filtr" not in page


def test_section_7_1_each_filter_alone_can_find_nothing(parent: Client, bank: Bank):
    empty = bank.create_envelope("Prázdná")
    for url in (
        f"{envelope_url('Hrad')}?type=TRANSFER",
        f"{history_url('Eva')}?envelope={empty}",
    ):
        page = main(parent.get(url))
        assert "There is nothing in this filter" in page
        assert "No movements yet" not in page


@pytest.mark.parametrize(
    "query",
    [
        "type=GIFT",
        "envelope=x",
        "envelope=00000000-0000-4000-8000-000000000000",
        "page=0",
        "page=-1",
        "page=x",
        "page=2",
        f"page={'9' * 30}",
        f"page={'9' * 5_000}",
        f"text={'x' * 201}",
        "text=%00",
    ],
)
def test_section_7_1_wrong_filter_is_not_found(parent: Client, query: str):
    assert parent.get(f"{history_url('Eva')}?{query}").status_code == 404


def test_section_7_1_envelope_of_another_child_is_not_found(parent: Client):
    other = Envelope.objects.get(profile__name="Jan").id
    assert parent.get(f"{history_url('Eva')}?envelope={other}").status_code == 404
    # On the page of an envelope the value means nothing.
    assert parent.get(f"{envelope_url('Hrad')}?envelope={other}").status_code == 200


@pytest.mark.parametrize("query", ["", "?type=&text=&envelope=", f"?text={'x' * 200}"])
def test_section_7_1_empty_values_and_longest_text(parent: Client, query: str):
    assert parent.get(f"{history_url('Eva')}{query}").status_code == 200


def test_section_7_8_history_of_an_unknown_child(parent: Client):
    unknown = "00000000-0000-4000-8000-000000000000"
    assert parent.get(f"/children/{unknown}/history").status_code == 404


def test_section_7_1_links_keep_the_filter(parent: Client, bank: Bank):
    post_many(bank, bank.savings, [100] * 120)
    Item.objects.update(note="A & B")
    url = f"/envelopes/{bank.savings}?type=PARENT_BONUS&text=A+%26+B"
    seen: list[int] = []
    newer_links: list[str | None] = []
    path = url.partition("?")[0]
    for expected in ({"Older"}, {"Older", "Newer"}, {"Newer"}):
        page = main(parent.get(url))
        seen.append(len(items(page)))
        links = {
            label: link.replace("&amp;", "&")
            for link, label in re.findall(r'<a href="([^"]*)">(Older|Newer)</a>', page)
        }
        assert set(links) == expected
        assert all("type=PARENT_BONUS&text=A+%26+B" in link for link in links.values())
        # "Newer" leads one page back, and the first page has no number.
        newer_links.append(links.get("Newer"))
        url = path + links.get("Older", "")
    assert seen == [50, 50, 21]
    query = "?type=PARENT_BONUS&text=A+%26+B"
    assert newer_links == [None, query, f"{query}&page=2"]


def test_dat_004_historical_name(parent: Client):
    page = main(parent.get(envelope_url("Hrad")))
    assert all("Envelope: Lego" in item for item in items(page))


def test_opr_017_every_reason_has_a_text(parent: Client):
    assert set(MATCHING_REASONS) == set(MatchingReason)
    assert set(ITEM_TYPES) == set(ItemType)
    assert set(CORRECTION_CATEGORIES) == set(CorrectionCategory)
    url = f"{envelope_url('Hrad')}?type=CHILD_DEPOSIT"
    texts = set()
    for reason in MatchingReason:
        Item.objects.filter(type="CHILD_DEPOSIT", envelope__name="Hrad").update(
            matching_reason=reason.value
        )
        [shown] = items(main(parent.get(url)))
        assert "The parent added" in shown
        # "expired" and the like are also ordinary words, so only these can be told apart.
        assert reason.value not in shown or reason.value.islower()
        texts.add(shown)
    assert len(texts) == len(MatchingReason)
    # An envelope that never had matching says nothing about it.
    [shown] = items(main(parent.get(f"{envelope_url('Kolo')}?type=CHILD_DEPOSIT")))
    assert "The parent" not in shown


def test_opr_017_no_raw_values(parent: Client):
    text = " ".join(items(main(parent.get(history_url("Eva")))))
    for item_type in ItemType:
        assert item_type.value not in text
        assert str(ITEM_TYPES[item_type]) in text
    for category in CorrectionCategory:
        Item.objects.filter(type="CORRECTION").update(correction_category=category.value)
        shown = items(main(parent.get(f"{envelope_url('Hrad')}?type=CORRECTION")))
        assert f"Category: {CORRECTION_CATEGORIES[category]}" in shown[0]
        assert "ownDeposits" not in shown[0]


def test_opr_008_corrected_item_and_other_envelope(parent: Client):
    corrections = items(main(parent.get(f"{envelope_url('Hrad')}?type=CORRECTION")))
    assert "Corrects: Own deposit +8 Kč, July 12, 2026, 5:58 p.m." in corrections[1]
    assert "Corrects" not in corrections[0]
    [transfer] = items(main(parent.get(f"{envelope_url('Kolo')}?type=TRANSFER")))
    assert "+7 Kč" in transfer
    assert "From: " in transfer
    page = main(parent.get(f"{history_url('Eva')}?type=TRANSFER"))
    assert "\N{MINUS SIGN}7 Kč" in items(page)[1]
    assert "To: Kolo" in items(page)[1]


def test_fr_3_6_interest_shows_its_calculation(parent: Client, bank: Bank):
    post_many(bank, bank.savings, [100_000 - balance(bank.savings)])
    bank.settle(SUNDAY + 2 * WEEK)
    url = f"/envelopes/{bank.savings}?type=INTEREST"
    shown = items(main(parent.get(url)))[0]
    assert "Interest July 26, 2026, 6 p.m." in shown
    assert shown.endswith("+10 Kč")
    assert "1,000 Kč \u00d7 1 % per week" in shown
    assert "planned" not in shown
    assert "reduced" not in shown
    CompletedCycleRow.objects.update(capped=True)
    assert "The interest was reduced" in items(main(parent.get(url)))[0]


@pytest.mark.parametrize(("delay", "shown"), [(60 * MINUTE, False), (60 * MINUTE + 1, True)])
def test_tim_004_late_interest_shows_both_times(
    parent: Client, bank: Bank, delay: int, shown: bool
):
    bank.settle(SUNDAY + 2 * WEEK + delay)
    newest = items(main(parent.get(f"/envelopes/{bank.savings}?type=INTEREST")))[0]
    assert "July 26, 2026, 7 p.m." in newest
    assert ("It was planned for July 26, 2026, 6 p.m." in newest) == shown


def test_section_7_1_chart_text(parent: Client, bank: Bank, settings: Any):
    lego = bank.create_envelope("Lego")
    url = f"/envelopes/{lego}"
    assert "<figure" not in main(parent.get(url))
    post_many(bank, lego, [100_000])
    assert "<figure" not in main(parent.get(url))
    post_many(bank, lego, [3_000])
    page = main(parent.get(url))
    text = "Chart: growth from 1,000 to 1,030 Kč."
    assert re.search(rf'<svg[^>]* role="img" aria-label="{text}"', page.replace("\xa0", " "))
    assert f'<figcaption class="caption">{text}</figcaption>' in page.replace("\xa0", " ")
    settings.LANGUAGE_CODE = "cs"
    assert "Graf: růst z 1 000 na 1 030 Kč." in words(main(parent.get(url)))
    settings.LANGUAGE_CODE = "en"
    post_many(bank, lego, [-50_050])
    assert "Chart: change from 1,000 to 529.50 Kč." in words(main(parent.get(url)))
    # The same balance at both ends is no growth.
    post_many(bank, lego, [47_050])
    assert "Chart: change from 1,000 to 1,000 Kč." in words(main(parent.get(url)))


def test_section_7_1_chart_has_no_decimal_comma(parent: Client, czech: None):
    page = main(parent.get(envelope_url("Hrad")))
    [svg] = re.findall(r"<svg[^>]* role=\"img\".*?</svg>", page, re.S)
    for number in re.findall(r' (?:[xy][12]?|d)="([^"]*)"', svg):
        assert re.fullmatch(r"[MHVZ\d. -]+", number)


def test_nfr_1_1_htmx_replaces_only_the_history(parent: Client):
    for url in (envelope_url("Hrad"), history_url("Eva")):
        page = main(parent.get(url))
        assert page.count('id="history"') == 1
        [section] = re.findall(r'<div id="history"[^>]*>', page)
        assert 'hx-boost="true"' in section
        assert 'hx-target="#history"' in section


@pytest.mark.parametrize("query", ["", "?type=PARENT_BONUS&page=2", "?text=nothing"])
def test_nfr_1_1_fragment_and_full_page_have_the_same_items(parent: Client, bank: Bank, query: str):
    post_many(bank, bank.savings, [100] * 60)
    for path in (f"/envelopes/{bank.savings}", history_url("Eva")):
        full = main(parent.get(path + query))
        fragment = without_look(parent.get(path + query, headers=HTMX).text)
        assert "<html" not in fragment
        assert "<figure" not in fragment
        assert fragment.strip()
        assert fragment.strip() in full
        assert items(fragment) == items(full)
        # Another part of the page may use HTMX for something else.
        other = parent.get(path + query, headers={**HTMX, "HX-Target": "other"})
        assert "<html" in other.content.decode()


def test_section_6_5_history_in_child_view(parent: Client):
    parent.post("/lock")
    for url in (envelope_url("Hrad"), history_url("Eva")):
        page = main(parent.get(f"{url}?type=CORRECTION"))
        assert len(items(page)) == 2
        assert 'method="post"' not in page


def test_loc_008_notes_are_escaped(parent: Client):
    Item.objects.update(note="<b>x</b>", envelope_name_at_time="<i>y</i>")
    page = main(parent.get(history_url("Eva"), {"text": "<b>x"}))
    assert "&lt;b&gt;x&lt;/b&gt;" in page
    assert not re.findall(r"<[bi]>", page)


def test_tim_002_history_settles_due_interest(parent: Client, bank: Bank):
    before = len(items(main(parent.get(history_url("Eva")))))
    bank.clock.set(SUNDAY + 2 * WEEK)
    assert len(items(main(parent.get(history_url("Eva"))))) > before


def balance(envelope_id: str) -> int:
    return sum(
        Item.objects.filter(envelope_id=envelope_id).values_list("balance_delta_halers", flat=True)
    )
