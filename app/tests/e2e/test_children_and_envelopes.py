"""Adding and editing children and envelopes (issue #154)."""

import html
from typing import Any

import pytest
from django.test import Client

from domain.clock import FakeClock
from persistence.models import Envelope, Operation, Profile
from tests.e2e.conftest import PASSWORD, SignIn
from tests.e2e.test_bank_pages import UNKNOWN_ID, child_url, envelope_url, main, words
from tests.e2e.test_changes import ENTRIES_KEPT, inputs
from tests.integration.test_settlement import SUNDAY, WEEK, Bank

pytestmark = pytest.mark.django_db

FULL_WEEK = "The first interest after this change will be at the full weekly amount even for a"


def submit(browser: Client, url: str, **typed: str) -> Any:
    """Open the form, type and send it, as a browser does."""
    fields = {name: html.unescape(value) for name, value in inputs(main(browser.get(url))).items()}
    return browser.post(url, {**fields, **typed})


def envelopes(name: str) -> list[tuple[Any, ...]]:
    """What a parent entered about the envelopes with this name."""
    fields = ("description", "target_amount_halers", "is_default")
    return list(Envelope.objects.filter(name=name).values_list(*fields))


# Children


def test_us_1_1_add_a_child(parent: Client):
    assert 'href="/children/new">Add a child</a>' in main(parent.get("/"))
    response = submit(parent, "/children/new", name="  Anna Marie ")
    assert response["Location"] == child_url("Anna Marie")
    page = main(parent.get(response["Location"]))
    assert "The child was added." in page
    assert "Anna Marie 0 Kč Total balance" in words(page)


def test_section_7_8_first_child(
    server: None, activated_bank: FakeClock, client: Client, sign_in: SignIn
):
    sign_in()
    page = main(client.get("/"))
    assert '<a href="/children/new">Create the first child</a>' in page
    assert "Add a child" not in page
    client.post("/lock")
    page = main(client.get("/"))
    assert "Create the first child" in page
    assert "/children/new" not in page


@pytest.mark.parametrize(("language", "name"), [("cs", "Spoření"), ("en", "Savings")])
def test_opr_022_first_envelope_is_named_in_czech(
    parent: Client, settings: Any, language: str, name: str
):
    settings.LANGUAGE_CODE = language
    submit(parent, "/children/new", name="Anna")
    envelope = Envelope.objects.get(profile__name="Anna")
    assert (envelope.name, envelope.is_default) == (name, True)


def test_spr_029_no_child_before_activation(server: None, client: Client, sign_in: SignIn):
    sign_in()
    response: Any = client.get("/children/new")
    assert (response.status_code, response["Location"]) == (302, "/")
    page = main(client.post("/children/new", {"name": "Anna", "token": "x"}))
    assert "The form has expired." in page
    page = main(client.post("/children/new", inputs(page) | {"name": "Anna"}))
    assert "The bank is not set up yet. Nothing was saved." in page
    assert not Profile.objects.exists()


def test_tim_018_child_is_added_once(parent: Client):
    fields = inputs(main(parent.get("/children/new"))) | {"name": "Anna"}
    answers: list[Any] = [parent.post("/children/new", fields) for _ in range(2)]
    assert [answer["Location"] for answer in answers] == [child_url("Anna")] * 2


def test_dat_004_rename_a_child(parent: Client):
    url = child_url("Eva")
    assert f'href="{url}/edit"' in main(parent.get(url))
    page = main(parent.get(f"{url}/edit"))
    assert (inputs(page)["name"], inputs(page)["seen_name"]) == ("Eva", "Eva")
    response = submit(parent, f"{url}/edit", name="Evička")
    assert response["Location"] == url
    page = main(parent.get(url))
    assert "<h1>Evička</h1>" in page
    assert "The name was changed." in page


def test_opr_029_child_renamed_meanwhile(parent: Client):
    url = f"{child_url('Eva')}/edit"
    fields = inputs(main(parent.get(url)))
    Profile.objects.filter(name="Eva").update(name="<Evka>")
    page = main(parent.post(url, fields | {"name": "Evička"}))
    assert "The name has changed in the meantime. It is now: &lt;Evka&gt;" in page
    assert "Nothing was saved." in page
    again = {name: html.unescape(value) for name, value in inputs(page).items()}
    assert (again["name"], again["seen_name"]) == ("Evička", "<Evka>")
    assert parent.post(url, again).status_code == 302
    assert Profile.objects.filter(name="Evička").exists()


# Envelopes


def test_fr_2_1_add_an_envelope(parent: Client, czech: None):
    url = f"{child_url('Eva')}/envelopes/new"
    assert f'href="{url}"' in main(parent.get(child_url("Eva")))
    page = main(parent.get(url))
    assert "První úrok po této změně bude v plné týdenní výši i za kratší období." in page
    assert "Eva" in words(page)
    response = submit(parent, url, name="Vlak", goal="2 500,50", description="https://vlak.example")
    assert response["Location"] == envelope_url("Vlak")
    assert envelopes("Vlak") == [("https://vlak.example", 250_050, False)]
    assert Envelope.objects.get(name="Vlak").profile.name == "Eva"


def test_fr_2_1_only_the_name_is_required(parent: Client):
    url = f"{child_url('Eva')}/envelopes/new"
    assert FULL_WEEK in main(parent.get(url))
    submit(parent, url, name="Vlak")
    assert envelopes("Vlak") == [("", None, False)]


def test_opr_022_edit_the_default_envelope(parent: Client, bank: Bank):
    url = f"/envelopes/{bank.savings}"
    assert f'href="{url}/edit"' in main(parent.get(url))
    assert FULL_WEEK not in main(parent.get(f"{url}/edit"))
    response = submit(parent, f"{url}/edit", name="Prasátko", goal="1000", description=" Na kolo ")
    assert response["Location"] == url
    assert envelopes("Prasátko") == [("Na kolo", 100_000, True)]
    assert "The envelope was changed." in main(parent.get(url))


def test_opr_023_goal_can_be_removed(parent: Client):
    Envelope.objects.filter(name="Hrad").update(target_amount_halers=150_050)
    url = f"{envelope_url('Hrad')}/edit"
    assert inputs(main(parent.get(url)))["goal"] == "1500.50"
    page = main(submit(parent, url, goal="0"))
    assert "The amount must be from 0.01 Kč" in words(page)
    assert envelopes("Hrad") == [("", 150_050, False)]
    submit(parent, url, goal="")
    assert envelopes("Hrad") == [("", None, False)]


def test_opr_023_unchanged_goal_in_czech(parent: Client, czech: None):
    Envelope.objects.filter(name="Hrad").update(target_amount_halers=150_050)
    url = f"{envelope_url('Hrad')}/edit"
    assert inputs(main(parent.get(url)))["goal"] == "1500,50"
    assert submit(parent, url).status_code == 302
    assert envelopes("Hrad") == [("", 150_050, False)]


def test_opr_029_envelope_changed_meanwhile(parent: Client):
    url = f"{envelope_url('Hrad')}/edit"
    fields = inputs(main(parent.get(url)))
    changed = {"name": "Zámek", "description": "", "target_amount_halers": 5_000}
    Envelope.objects.filter(name="Hrad").update(**changed)
    page = main(parent.post(url, fields | {"goal": "70", "description": "Můj"}))
    text = words(page)
    assert "The envelope has changed in the meantime." in text
    assert "Name: Zámek. Goal: 50 Kč. Caption: none." in text
    assert "Nothing was saved." in text
    again = inputs(page)
    assert (again["name"], again["goal"], again["description"]) == ("Hrad", "70", "Můj")
    assert envelopes("Zámek") == [("", 5_000, False)]
    assert parent.post(url, again).status_code == 302
    assert envelopes("Hrad") == [("Můj", 7_000, False)]


def test_opr_029_goal_removed_meanwhile(parent: Client):
    Envelope.objects.filter(name="Hrad").update(target_amount_halers=5_000)
    url = f"{envelope_url('Hrad')}/edit"
    fields = inputs(main(parent.get(url)))
    Envelope.objects.filter(name="Hrad").update(target_amount_halers=None)
    page = main(parent.post(url, fields | {"goal": "70"}))
    assert "Goal: none." in words(page)
    again = inputs(page)
    assert (again["goal"], again["seen_goal"]) == ("70", "")
    assert parent.post(url, again).status_code == 302
    assert envelopes("Hrad") == [("", 7_000, False)]


def test_tim_002_opening_a_form_settles_due_interest(parent: Client, bank: Bank):
    before = Operation.objects.count()
    bank.clock.set(SUNDAY + 2 * WEEK)
    parent.post("/unlock", {"password": PASSWORD})
    assert Operation.objects.count() == before
    main(parent.get(f"{child_url('Eva')}/edit"))
    assert Operation.objects.count() == before + 1


def test_opr_029_change_during_unlocking_is_noticed(parent: Client):
    url = f"{envelope_url('Hrad')}/edit"
    fields = inputs(main(parent.get(url)))
    parent.post("/lock")
    refused: Any = parent.post(url, fields | {"description": "Můj"})
    Envelope.objects.filter(name="Hrad").update(name="Zámek")
    parent.post(refused["Location"], {"password": PASSWORD})
    page = main(parent.get(url))
    assert ENTRIES_KEPT in page
    assert inputs(page)["description"] == "Můj"
    page = main(parent.post(url, inputs(page)))
    assert "The envelope has changed in the meantime." in page


# Names and captions


@pytest.mark.parametrize(
    ("field", "typed", "reason"),
    [
        ("name", "", "This field is empty."),
        ("name", " \u00a0 ", "Use 1 to 30 characters."),
        ("name", "x" * 31, "Use 1 to 30 characters."),
        ("name", "a\tb", "The text contains a tab, line break or other control"),
        ("name", "Lego\n", "The text contains a tab"),
        ("name", "a\x00b", "The text contains a tab"),
        ("description", "x" * 201, "Use at most 200 characters."),
        ("description", "\tx", "The text contains a tab"),
    ],
)
def test_section_5_1_names_and_captions(parent: Client, field: str, typed: str, reason: str):
    before = Envelope.objects.count()
    url = f"{child_url('Eva')}/envelopes/new"
    page = main(submit(parent, url, **({"name": "Vlak"} | {field: typed})))
    assert reason in words(page)
    assert "Nothing was saved." in words(page)
    assert f'id="id_{field}_error"' in page
    assert Envelope.objects.count() == before


def test_section_5_1_longest_name_and_caption(parent: Client):
    url = f"{child_url('Eva')}/envelopes/new"
    submit(parent, url, name=f" {'ř' * 30} ", description=f" {'ž' * 200} ")
    assert envelopes("ř" * 30) == [("ž" * 200, None, False)]


# Archived and unknown ones


def test_opr_024_archived_ones_have_no_forms(parent: Client):
    jan, old = child_url("Jan"), envelope_url("Staré")
    for url in (jan, old):
        assert "/edit" not in main(parent.get(url))
        assert "/new" not in main(parent.get(url))
    for url, page in (
        (f"{jan}/edit", jan),
        (f"{jan}/envelopes/new", jan),
        (f"{old}/edit", old),
    ):
        response: Any = parent.get(url)
        assert (response.status_code, response["Location"]) == (302, page)


def test_opr_024_archived_while_the_form_was_open(parent: Client):
    url = f"{envelope_url('Kolo')}/edit"
    fields = inputs(main(parent.get(url)))
    Envelope.objects.filter(name="Kolo").update(archived=True)
    page = main(parent.post(url, fields | {"name": "Koloběžka"}))
    assert "This envelope is archived, so it can only be viewed. Nothing was saved." in page
    assert envelopes("Kolo")


def test_section_7_8_forms_of_unknown_ids(parent: Client):
    for url in (
        f"/children/{UNKNOWN_ID}/edit",
        f"/children/{UNKNOWN_ID}/envelopes/new",
        f"/envelopes/{UNKNOWN_ID}/edit",
    ):
        assert parent.get(url).status_code == 404
        assert parent.post(url, {"name": "x"}).status_code == 404
