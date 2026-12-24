"""Links in a caption (issue #151)."""

import re

import pytest

from web.templatetags.captions import with_links


@pytest.mark.parametrize(
    ("caption", "links"),
    [
        ("Velký hrad", []),
        ("viz https://lego.example/hrad.", ["https://lego.example/hrad"]),
        ("(http://lego.example)", ["http://lego.example"]),
        ("https://cs.example/Hrad_(stavba)", ["https://cs.example/Hrad_(stavba)"]),
        (
            "HTTPS://LEGO.EXAMPLE/a, https://b.example?",
            ["HTTPS://LEGO.EXAMPLE/a", "https://b.example"],
        ),
        ('https://a.example/"onclick="x', ["https://a.example/"]),
        ("https://a.example/<script>", ["https://a.example/"]),
        ("javascript:alert(1) www.lego.example a@b.example ftp://a.example", []),
        ("javascript://a.example/%0aalert(1)", []),
        ("https:// https://. xhttps://a.example", []),
    ],
)
def test_loc_008_only_web_addresses_are_links(caption: str, links: list[str]):
    page = with_links(caption)
    assert re.findall(r'<a href="([^"]*)" rel="noopener noreferrer">', page) == links


def test_loc_008_the_rest_is_escaped_and_kept():
    page = with_links("<b>a</b> https://a.example/?x=1&y=2! & 'c'")
    assert page == (
        "&lt;b&gt;a&lt;/b&gt; "
        '<a href="https://a.example/?x=1&amp;y=2" rel="noopener noreferrer">'
        "https://a.example/?x=1&amp;y=2</a>! &amp; &#x27;c&#x27;"
    )
