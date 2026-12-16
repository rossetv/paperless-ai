"""Tests for search.svg: a hostile SVG comes out as plain drawing or not at all."""

from __future__ import annotations

import re

import pytest

from search.svg import MAX_ELEMENTS, MAX_SVG_CHARS, sanitize_svg

_NS = 'xmlns="http://www.w3.org/2000/svg"'
_XLINK = 'xmlns:xlink="http://www.w3.org/1999/xlink"'
_BAR = '<rect x="1" y="2" width="10" height="20" fill="#f5a623"/>'


def _svg(inner: str, attrs: str = "") -> str:
    return f"<svg {_NS} {_XLINK} {attrs} viewBox='0 0 100 50'>{_BAR}{inner}</svg>"


def _harmless(svg: str | None) -> None:
    """Nothing in the cleaned drawing can run, load or link anything."""
    assert svg is not None
    lowered = svg.lower().replace(_NS.lower(), "").replace(_XLINK.lower(), "")
    for bad in (
        "script",
        "javascript",
        "data:",
        "http:",
        "https:",
        "foreignobject",
        "<image",
        "<style",
        "<a ",
        "<iframe",
        "<body",
        "<!doctype",
        "<!entity",
        "<?",
        "evil",
    ):
        assert bad not in lowered, bad
    assert not re.search(r"\son\w+\s*=", lowered)
    assert "url(" not in lowered.replace("url(#grad)", "")
    assert "<rect" in svg


HOSTILE = {
    "script element": "<script>alert('evil')</script>",
    "upper-case script": "<SCRIPT>alert('evil')</SCRIPT>",
    "namespaced script": "<svg:script xmlns:svg='http://www.w3.org/2000/svg'>evil()</svg:script>",
    "onload on a shape": "<circle cx='5' cy='5' r='3' onload='evil()'/>",
    "mixed-case handler": "<circle cx='5' cy='5' r='3' OnClIcK='evil()'/>",
    "javascript href": "<use href='javascript:evil()'/>",
    "spaced javascript href": "<use href=' jav&#x09;ascript:evil()'/>",
    "xlink to http": "<use xlink:href='http://evil.example/x.svg#a'/>",
    "image href http": "<image href='http://evil.example/x.png' width='9' height='9'/>",
    "link element": "<a href='http://evil.example'><text>evil</text></a>",
    "foreignObject html": (
        "<foreignObject width='9' height='9'>"
        "<body xmlns='http://www.w3.org/1999/xhtml'><iframe src='http://evil.example'/>"
        "</body></foreignObject>"
    ),
    "style element url": "<style>rect{fill:url(http://evil.example/x)}</style>",
    "style attribute url": "<rect width='1' height='1' style='fill:url(http://evil.example)'/>",
    "fill url http": "<rect width='1' height='1' fill='url(http://evil.example/#g)'/>",
    "fill url escaped": "<rect width='1' height='1' fill='u\\72 l(//evil.example/x)'/>",
    "data uri fill": "<rect width='1' height='1' fill='url(data:image/png;base64,AAAA)'/>",
    "data in text-free attr": "<path d='M0 0' transform='data:evil'/>",
    "processing instruction": "<?xml-stylesheet href='http://evil.example/s.css'?>",
    "animate sets href": (
        "<animate attributeName='href' to='javascript:evil()'/>"
        "<set attributeName='onclick' to='evil()'/>"
    ),
}


@pytest.mark.parametrize("inner", HOSTILE.values(), ids=HOSTILE.keys())
def test_a_hostile_part_is_removed_and_the_drawing_kept(inner: str) -> None:
    _harmless(sanitize_svg(_svg(inner)))


def test_a_handler_on_the_root_is_removed() -> None:
    _harmless(sanitize_svg(_svg("", attrs="onload='evil()'")))


def test_a_local_gradient_and_reference_are_kept() -> None:
    svg = sanitize_svg(
        _svg(
            "<defs><linearGradient id='grad'><stop offset='0' stop-color='#fff'/>"
            "</linearGradient><path id='p' d='M0 0L9 9'/></defs>"
            "<rect width='9' height='9' fill='url(#grad)'/>"
            "<text x='1' y='9'>Jan &amp; Feb</text>"
        )
    )

    _harmless(svg)
    assert svg is not None
    assert "url(#grad)" in svg
    assert "Jan &amp; Feb" in svg


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
            '<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
            '<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">]>'
            f"<svg {_NS}><text>&lol3;</text>{_BAR}</svg>",
            id="billion laughs",
        ),
        pytest.param(
            '<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            f"<svg {_NS}><text>&xxe;</text>{_BAR}</svg>",
            id="external entity",
        ),
        pytest.param(
            '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
            '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
            f"<svg {_NS}>{_BAR}</svg>",
            id="external dtd",
        ),
        pytest.param(
            f"<svg {_NS}><text>&undefined;</text>{_BAR}</svg>", id="unknown entity"
        ),
        pytest.param("<html><body>" + _BAR + "</body></html>", id="not an svg"),
        pytest.param(f"<svg {_NS}>{_BAR}", id="unclosed"),
        pytest.param(f"<svg {_NS}><script>evil()</script></svg>", id="nothing drawn"),
        pytest.param(_svg(" " * MAX_SVG_CHARS), id="too long"),
        pytest.param(_svg("<g/>" * MAX_ELEMENTS), id="too many elements"),
        pytest.param(_svg("<g>" * 200 + "</g>" * 200), id="too deep"),
        pytest.param(
            f"<svg {_NS}><text>\ud800</text>{_BAR}</svg>", id="lone surrogate"
        ),
        pytest.param(None, id="not text"),
    ],
)
def test_input_that_is_not_a_plain_drawing_gives_none(text: object) -> None:
    assert sanitize_svg(text) is None


def test_a_use_fan_out_carries_no_use_to_expand() -> None:
    levels = "".join(
        f"<g id='g{n}'>" + f"<use href='#g{n - 1}'/>" * 10 + "</g>"
        for n in range(1, 11)
    )
    svg = sanitize_svg(_svg(f"<g id='g0'><circle r='1'/></g>{levels}"))

    assert svg is not None
    assert "<use" not in svg and "<symbol" not in svg and "href" not in svg
