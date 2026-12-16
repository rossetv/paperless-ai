"""Tests for search.svg: a hostile SVG comes out as plain drawing or not at all."""

from __future__ import annotations

import re

import pytest

from search.svg import MAX_COORDINATES, MAX_ELEMENTS, MAX_SVG_CHARS, sanitize_svg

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


def test_nested_markers_and_patterns_carry_no_repeated_drawing() -> None:
    points = " ".join(f"{n % 2},{n % 3}" for n in range(40))
    markers = "".join(
        f"<marker id='m{n}'><polyline points='{points}' marker-mid='url(#m{n + 1})'/>"
        "</marker>"
        for n in range(4)
    )
    patterns = (
        "<pattern id='p0' width='1' height='1'><rect width='1' height='1' "
        "fill='url(#p1)'/></pattern><pattern id='p1' width='1' height='1'>"
        "<rect width='1' height='1' fill='url(#p0)'/></pattern>"
    )
    svg = sanitize_svg(
        _svg(
            f"<defs>{markers}{patterns}</defs>"
            f"<polyline points='{points}' marker-mid='url(#m0)' marker-end='url(#m0)'"
            " marker-start='url(#m0)'/><rect width='9' height='9' fill='url(#p0)'/>"
        )
    )

    assert svg is not None
    assert "marker" not in svg and "<pattern" not in svg
    assert "<polyline" in svg


@pytest.mark.parametrize("shape", ["polyline points='{}'", "path d='M{}'"])
def test_a_drawing_with_more_coordinates_than_the_cap_gives_none(shape: str) -> None:
    pairs = " ".join(f"{n % 7},{n % 5}" for n in range(1_000))
    full = f"<{shape.format(pairs)}/>" * (MAX_COORDINATES // 2_000)
    one_more = f"<{shape.format('1,1')}/>"

    assert sanitize_svg(_svg(full)) is not None
    assert sanitize_svg(_svg(full + one_more)) is None


@pytest.mark.parametrize(
    "attrs",
    [
        "width='10' height='30000000'",
        "width='30000000px' height='10'",
        "width='1e9' height='10'",
        "width='inf' height='10'",
        "width='10cm' height='10cm'",
    ],
)
def test_a_root_size_beyond_the_cap_gives_none(attrs: str) -> None:
    assert sanitize_svg(f"<svg {_NS} {attrs}>{_BAR}</svg>") is None


@pytest.mark.parametrize(
    "root",
    [
        "viewBox='0 0 10 30000000'",
        "viewBox='0,0,30000000,10'",
        "viewBox='0 0 0 10'",
        "viewBox='0 0 ten 10'",
        "width='10' height='3000'",
    ],
)
def test_a_root_of_extreme_or_broken_shape_gives_none(root: str) -> None:
    assert sanitize_svg(f"<svg {_NS} {root}>{_BAR}</svg>") is None


@pytest.mark.parametrize(
    "root",
    [
        "viewBox='0 0 400 20'",
        "viewBox='-5 -5 60 600'",
        "width='100%' height='240px' viewBox='0 0 640 240'",
        "width='640' height='32'",
        "",
    ],
)
def test_an_ordinary_chart_shape_is_kept(root: str) -> None:
    assert sanitize_svg(f"<svg {_NS} {root}>{_BAR}</svg>") is not None


def test_a_use_fan_out_carries_no_use_to_expand() -> None:
    levels = "".join(
        f"<g id='g{n}'>" + f"<use href='#g{n - 1}'/>" * 10 + "</g>"
        for n in range(1, 11)
    )
    svg = sanitize_svg(_svg(f"<g id='g0'><circle r='1'/></g>{levels}"))

    assert svg is not None
    assert "<use" not in svg and "<symbol" not in svg and "href" not in svg


@pytest.mark.parametrize("attribute", ["stroke-dasharray", "stroke-dashoffset"])
def test_a_dash_pattern_is_dropped_so_many_tiny_dashes_cannot_stall_a_browser(
    attribute: str,
) -> None:
    lines = "".join(
        f'<line x2="99" y1="{n % 100}" y2="{n % 100}"/>' for n in range(300)
    )
    svg = sanitize_svg(
        f'<svg {_NS} viewBox="0 0 100 100">'
        f'<g stroke="#fff" {attribute}=".0001">{lines}</g>'
        f'<circle r="5" fill="none" stroke="#fff" {attribute}="1"/></svg>'
    )

    assert svg is not None
    assert "dash" not in svg
    assert svg.count("<line") == 300
