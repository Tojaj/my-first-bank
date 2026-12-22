"""Name and note input tests (spec section 5, points 1 and 6)."""

from collections.abc import Callable

import pytest

from domain.errors import ControlCharacterError, TextLengthError
from domain.text import clean_name, clean_note


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (" Lego ", "Lego"),
        ("\u00a0Lego\u00a0", "Lego"),
        ("Moje  kolo", "Moje  kolo"),
        ("a" * 30, "a" * 30),
        (" " + "a" * 30 + " ", "a" * 30),
        ("\U0001f6b2" * 30, "\U0001f6b2" * 30),  # code points, not UTF-16 units
    ],
)
def test_clean_name_trims_only_the_ends(text: str, expected: str) -> None:
    assert clean_name(text) == expected


@pytest.mark.parametrize(("text", "length"), [("", 0), ("   ", 0), ("a" * 31, 31)])
def test_clean_name_refuses_length(text: str, length: int) -> None:
    with pytest.raises(TextLengthError) as caught:
        clean_name(text)
    error = caught.value
    assert (error.length, error.minimum, error.maximum) == (length, 1, 30)


@pytest.mark.parametrize("clean", [clean_name, clean_note])
@pytest.mark.parametrize(
    ("text", "position"),
    [("Anna\n", 4), ("A\tB", 1), ("\x00A", 0), ("A\x1f", 1)],
)
def test_control_characters_are_refused_even_at_the_ends(
    clean: Callable[[str], str], text: str, position: int
) -> None:
    with pytest.raises(ControlCharacterError) as caught:
        clean(text)
    assert caught.value.position == position


@pytest.mark.parametrize(
    ("text", "expected"),
    [("", ""), ("   ", ""), (" na kolo ", "na kolo"), ("a" * 200, "a" * 200)],
)
def test_clean_note_passes(text: str, expected: str) -> None:
    assert clean_note(text) == expected


def test_clean_note_refuses_201_characters() -> None:
    with pytest.raises(TextLengthError) as caught:
        clean_note("a" * 201)
    error = caught.value
    assert (error.length, error.minimum, error.maximum) == (201, 0, 200)
