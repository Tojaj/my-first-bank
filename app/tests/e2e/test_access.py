"""Every address of the app is protected (issue #112, spec sections 6 and NFR2.3).

The addresses are read from `mfb.urls`, so that a new page is covered without a change here. An
address that needs less protection has to be added to one of the lists below.
"""

import re
from collections.abc import Iterator
from typing import Any

import pytest
from django.http import HttpRequest, HttpResponse
from django.test import Client
from django.urls import Resolver404, URLPattern, URLResolver, get_resolver, include, path, resolve

from persistence.models import ParentAccount
from tests.e2e.conftest import PASSWORD, SignIn

pytestmark = pytest.mark.django_db

# A value for each path argument, by its name, for example {"profile_id": "1"}.
SAMPLE_VALUES: dict[str, str] = {}

# Answer without a session. Every other address redirects to the sign-in page.
OPEN_WITHOUT_SESSION = {"/healthz", "/sign-in", "/setup"}
# Accept a POST in child view. Every other address asks for the password.
POST_IN_CHILD_VIEW = {"/setup", "/sign-in", "/sign-out", "/lock", "/unlock"}


def every_path(urlconf: str, sample_values: dict[str, str]) -> list[str]:
    """One path for each pattern of `urlconf` and of the URL configurations it includes."""

    def walk(
        patterns: list[URLPattern | URLResolver], prefix: str
    ) -> Iterator[tuple[str, URLPattern]]:
        for pattern in patterns:
            route = prefix + str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                yield from walk(pattern.url_patterns, route)
            else:
                yield route, pattern

    paths = []
    for route, pattern in walk(get_resolver(urlconf).url_patterns, "/"):

        def sample(argument: re.Match[str], route: str = route) -> str:
            if argument[1] not in sample_values:
                pytest.fail(f"no sample value for {argument[1]!r} of the pattern {route!r}")
            return sample_values[argument[1]]

        filled = re.sub(r"<(?:\w+:)?(\w+)>", sample, route)
        try:
            found = resolve(filled, urlconf).func
        except Resolver404:
            found = None
        # Also catches a regular expression pattern, which cannot be filled in this way.
        if found is not pattern.callback:
            pytest.fail(f"the sample path {filled!r} does not lead to the pattern {route!r}")
        paths.append(filled)
    return paths


def paths_of_the_app() -> list[str]:
    paths = every_path("mfb.urls", SAMPLE_VALUES)
    # A collector that finds nothing would pass every test.
    assert {"/", "/healthz", "/accounts/new"} <= set(paths)
    return paths


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("with_account", [False, True])
def test_section_6_5_every_page_needs_a_session(
    request: pytest.FixtureRequest, method: str, with_account: bool
):
    if with_account:
        request.getfixturevalue("eva")
    open_paths = set()
    for url in paths_of_the_app():
        response: Any = getattr(Client(), method)(url)
        to_sign_in = (response.status_code, response.headers.get("Location")) == (
            302,
            f"/sign-in?next={url}",
        )
        if not to_sign_in:
            open_paths.add(url)
    assert open_paths == OPEN_WITHOUT_SESSION


def test_section_6_4_every_post_needs_write_mode(sign_in: SignIn):
    accepted = set()
    for url in paths_of_the_app():
        # A new browser each time, because some of these addresses end the session.
        browser = Client()
        sign_in(browser=browser)
        browser.post("/lock")
        response: Any = browser.post(url)
        to_unlock = (response.status_code, response.headers.get("Location")) == (
            303,
            f"/unlock?next={url}",
        )
        if not to_unlock:
            accepted.add(url)
    assert accepted == POST_IN_CHILD_VIEW


def test_nfr_2_3_every_post_needs_a_csrf_token(eva: ParentAccount):
    browser = Client(enforce_csrf_checks=True)
    browser.get("/sign-in")
    token = browser.cookies["csrftoken"].value
    browser.post(
        "/sign-in",
        {"sign_in_name": "eva", "password": PASSWORD, "csrfmiddlewaretoken": token},
    )
    for url in paths_of_the_app():
        home: Any = browser.get("/")
        assert 'action="/lock"' in home.text, "signed in and in write mode"
        assert browser.post(url).status_code == 403, url


# The collector itself, on a URL configuration with what the app does not use yet.


def _view(request: HttpRequest, **arguments: object) -> HttpResponse:
    return HttpResponse()


urlpatterns = [
    path("profiles/<int:profile_id>/", include([path("envelopes/<name>", _view)])),
]


def test_section_6_5_included_patterns_are_collected_with_sample_values():
    samples = {"profile_id": "7", "name": "lego"}
    assert every_path(__name__, samples) == ["/profiles/7/envelopes/lego"]


@pytest.mark.parametrize(
    ("samples", "message"),
    [
        ({"profile_id": "7"}, "no sample value for 'name' of the pattern"),
        ({"profile_id": "seven", "name": "lego"}, "does not lead to the pattern"),
    ],
)
def test_section_6_5_a_pattern_without_a_usable_sample_fails(samples: dict[str, str], message: str):
    with pytest.raises(pytest.fail.Exception, match=message) as failure:
        every_path(__name__, samples)
    assert "/profiles/<int:profile_id>/envelopes/<name>" in str(failure.value)
