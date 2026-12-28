"""The pictures of the guides for parents can be made (issue #259).

`make guide-pictures` runs this file too, and then keeps the pictures in docs/images/. The tests
do not compare pixels: whether a picture is good is for the person who commits it.
"""

import os
from pathlib import Path

import pytest
from playwright.sync_api import Page

from domain.clock import FakeClock
from persistence.models import ParentAccount
from tests.browser.conftest import NewContext
from tests.browser.guide_pictures import FAMILIES, PICTURES, Family, make_pictures
from tests.browser.picture import arrow_from, take_screen
from tests.integration.test_parents_guide import MAX_PICTURE_BYTES

IMAGES = Path(__file__).resolve().parents[3] / "docs" / "images"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("family", FAMILIES, ids=lambda family: family.language)
def test_every_picture_is_made(
    server: None, eva: ParentAccount, clock: FakeClock, new_context: NewContext, family: Family
):
    pictures = make_pictures(new_context, clock, family)
    assert list(pictures) == list(PICTURES)
    for name, picture in pictures.items():
        assert (picture[:4], picture[8:12]) == (b"RIFF", b"WEBP"), name
        assert len(picture) < MAX_PICTURE_BYTES, name
    if directory := os.environ.get("MFB_GUIDE_PICTURES"):
        for name, picture in pictures.items():
            (Path(directory) / f"{name}-{family.language}.webp").write_bytes(picture)


def test_every_picture_is_in_the_docs():
    expected = {f"{name}-{family.language}.webp" for name in PICTURES for family in FAMILIES}
    assert {path.name for path in IMAGES.glob("*.webp")} == expected


def page_with(page: Page, button_top: int, left: int = 20, width: int = 60) -> Page:
    """A page of 2000 px with one button, and a text to the right of it."""
    page.set_viewport_size({"width": 390, "height": 600})
    page.set_content(
        f"""<body style="margin:0;height:2000px;position:relative">
        <button style="position:absolute;top:{button_top}px;left:{left}px;width:{width}px;
          height:40px;border:0">Go</button>
        <p style="position:absolute;margin:0;top:{button_top}px;left:200px">Text beside it</p>"""
    )
    return page


def test_a_missing_button_stops_the_command(page: Page):
    page_with(page, 100)
    with pytest.raises(LookupError, match="#gone"):
        take_screen(page, 600, press="#gone")


def test_the_frame_follows_the_button(page: Page):
    tops = []
    for top in (100, 300):
        screen = take_screen(page_with(page, top), 600, press="button")
        assert screen.frame is not None
        assert len(screen.parts) == 1
        tops.append(screen.frame.top)
    assert tops[1] - tops[0] == 200


def test_a_long_page_is_cut_above_the_button(page: Page):
    screen = take_screen(page_with(page, 1500), 600, press="button")
    first, second = screen.parts
    assert first.top == 0
    assert second.top > first.height
    assert first.height + second.height == 600
    assert screen.frame is not None
    assert first.height < screen.frame.top < screen.frame.bottom < 600


def test_the_arrow_goes_around_the_text(page: Page):
    screen = take_screen(page_with(page, 300), 600, press="button")
    assert screen.frame is not None
    ys = {y for _x, y in arrow_from(screen)}
    # Up from the button, then to the edge above the text.
    assert min(ys) < screen.frame.top
    assert arrow_from(screen)[-1] == (390, min(ys))


def test_the_arrow_of_a_wide_button_goes_straight(page: Page):
    screen = take_screen(page_with(page, 300, left=220, width=160), 600, press="button")
    assert screen.frame is not None
    assert arrow_from(screen) == [(screen.frame.right, 320), (390, 320)]
