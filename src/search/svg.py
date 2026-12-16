"""Clean a model-written SVG down to plain drawing.

The model writes the SVG from document text anyone can mail the owner, so it
is hostile input. :func:`sanitize_svg` parses it with entity declarations,
DOCTYPEs and external entities refused, keeps only allow-listed drawing
elements and presentational attributes, and writes a fresh document from
them: no script, event handler, foreignObject, style, link, image, external
or ``data:`` reference survives, and a reference may point only inside the
drawing (``#id``). Nothing that redraws other content survives either (no
``use``, ``marker`` or ``pattern``), and the drawing's coordinates and the
root's size and shape are capped, so it cannot hang or stretch the page.
"""

from __future__ import annotations

import math
import re
from typing import NoReturn
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

MAX_SVG_CHARS = 200_000
MAX_ELEMENTS = 4_000
# Numbers across every path's d and every polyline's or polygon's points: about
# 10,000 points, room for a year of daily values in several series.
MAX_COORDINATES = 20_000
_MAX_DEPTH = 64

_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"
# The separator expat puts between a namespace and a local name.
_SEP = " "

_ELEMENTS = frozenset(
    {
        "svg",
        "g",
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "text",
        "tspan",
        "title",
        "desc",
        "defs",
        "linearGradient",
        "radialGradient",
        "stop",
        "clipPath",
    }
)
# Elements that draw something; a drawing without one is empty.
_DRAWN = frozenset(
    {
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "text",
    }
)
_TEXT_HOLDERS = frozenset({"text", "tspan", "title", "desc"})

_ATTRIBUTES = frozenset(
    {
        "id",
        "viewBox",
        "preserveAspectRatio",
        "width",
        "height",
        "x",
        "y",
        "x1",
        "y1",
        "x2",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "fx",
        "fy",
        "fr",
        "d",
        "points",
        "pathLength",
        "transform",
        "fill",
        "fill-opacity",
        "fill-rule",
        "stroke",
        "stroke-width",
        "stroke-opacity",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-dasharray",
        "stroke-dashoffset",
        "stroke-miterlimit",
        "opacity",
        "color",
        "visibility",
        "display",
        "clip-path",
        "clip-rule",
        "clipPathUnits",
        "font-family",
        "font-size",
        "font-weight",
        "font-style",
        "text-anchor",
        "dominant-baseline",
        "alignment-baseline",
        "baseline-shift",
        "letter-spacing",
        "word-spacing",
        "text-decoration",
        "dx",
        "dy",
        "rotate",
        "textLength",
        "lengthAdjust",
        "offset",
        "stop-color",
        "stop-opacity",
        "gradientUnits",
        "gradientTransform",
        "spreadMethod",
        "vector-effect",
        "shape-rendering",
        "role",
        "aria-label",
        "aria-hidden",
    }
)
_MAX_ATTRIBUTE_CHARS = 20_000
_LOCAL_URL = re.compile(r"url\(\s*(['\"]?)#[A-Za-z_][\w.\-]*\1\s*\)", re.IGNORECASE)
_SCHEME = re.compile(r"(?:javascript|vbscript|data|file|https?):", re.IGNORECASE)
# Spaces and control characters a browser skips inside a scheme name.
_SKIPPED = re.compile(r"[\s\x00-\x1f\x7f]+")
_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_LENGTH = re.compile(r"\s*((?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*(px|%)?\s*")
# The root's largest width or height, and its longest side over its shortest:
# the figure's own size and shape become the page's.
_MAX_SIDE = 4_096
_MAX_ASPECT = 20


class _Refused(Exception):
    """Input that is not a plain drawing: a DOCTYPE, an entity, too big."""


def _safe_value(value: str) -> bool:
    """Whether an attribute value carries no reference out of the drawing."""
    if len(value) > _MAX_ATTRIBUTE_CHARS or "\\" in value:
        # A backslash is a CSS escape, which can spell url( or a scheme.
        return False
    if _SCHEME.search(_SKIPPED.sub("", value)):
        return False
    return "url(" not in _SKIPPED.sub("", _LOCAL_URL.sub("", value)).lower()


def _local_name(name: str) -> tuple[str, str]:
    """The namespace and local name of an expat name."""
    namespace, _, local = name.rpartition(_SEP)
    return namespace, local


def _keep_attribute(name: str, value: str) -> tuple[str, str] | None:
    """The attribute as written out, or ``None`` when it is not kept."""
    namespace, local = _local_name(name)
    if namespace or local not in _ATTRIBUTES:
        return None
    return (local, value) if _safe_value(value) else None


def _plain_shape(width: float, height: float) -> bool:
    return (
        math.isfinite(width)
        and math.isfinite(height)
        and 0 < width <= height * _MAX_ASPECT
        and 0 < height <= width * _MAX_ASPECT
    )


def _plain_root(attributes: dict[str, str]) -> bool:
    """Whether the root's size and viewBox give a figure of ordinary shape."""
    sides: list[float] = []
    for name in ("width", "height"):
        value = attributes.get(name)
        if value is None:
            continue
        length = _LENGTH.fullmatch(value)
        if length is None or not 0 < float(length[1]) <= _MAX_SIDE:
            return False
        if length[2] != "%":
            sides.append(float(length[1]))
    if len(sides) == 2 and not _plain_shape(*sides):
        return False
    view_box = attributes.get("viewBox")
    if view_box is None:
        return True
    parts = re.split(r"[\s,]+", view_box.strip())
    if len(parts) != 4 or not all(_NUMBER.fullmatch(part) for part in parts):
        return False
    return _plain_shape(float(parts[2]), float(parts[3]))


class _Cleaner:
    def __init__(self) -> None:
        self.out: list[str] = []
        # The open elements: each one's local name, or None when dropped.
        self.open: list[str | None] = []
        self.elements = 0
        self.coordinates = 0
        self.drawn = False

    def start(self, name: str, attributes: dict[str, str]) -> None:
        self.elements += 1
        if self.elements > MAX_ELEMENTS or len(self.open) >= _MAX_DEPTH:
            raise _Refused
        namespace, local = _local_name(name)
        root = not self.open
        kept = (
            (root or self.open[-1] is not None)
            and namespace in ("", _SVG_NS)
            and local in _ELEMENTS
            and (local == "svg") == root
        )
        if root and not (kept and _plain_root(attributes)):
            raise _Refused
        self.open.append(local if kept else None)
        if not kept:
            return
        self.drawn = self.drawn or local in _DRAWN
        parts = [local]
        if root:
            parts += [f'xmlns="{_SVG_NS}"', f'xmlns:xlink="{_XLINK_NS}"']
        for attribute, value in attributes.items():
            pair = _keep_attribute(attribute, value)
            if pair is None:
                continue
            if pair[0] in ("d", "points"):
                self.coordinates += len(_NUMBER.findall(pair[1]))
                if self.coordinates > MAX_COORDINATES:
                    raise _Refused
            parts.append(f"{pair[0]}={quoteattr(pair[1])}")
        self.out.append("<" + " ".join(parts) + ">")

    def end(self, _name: str) -> None:
        local = self.open.pop()
        if local is not None:
            self.out.append(f"</{local}>")

    def text(self, data: str) -> None:
        if self.open and self.open[-1] in _TEXT_HOLDERS:
            self.out.append(escape(data))


def _refuse(*_args: object) -> NoReturn:
    raise _Refused


def sanitize_svg(text: object) -> str | None:
    """The drawing in *text*, rebuilt from safe parts only; ``None`` when none is.

    ``None`` for anything that is not a string, is over :data:`MAX_SVG_CHARS`
    or :data:`MAX_ELEMENTS` or :data:`MAX_COORDINATES`, does not parse, has a
    DOCTYPE or an entity, has a root other than ``svg`` or one of extreme size
    or shape, or draws nothing once cleaned.
    """
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_SVG_CHARS:
        return None
    cleaner = _Cleaner()
    parser = expat.ParserCreate(namespace_separator=_SEP)
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.UnparsedEntityDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse
    parser.StartElementHandler = cleaner.start
    parser.EndElementHandler = cleaner.end
    parser.CharacterDataHandler = cleaner.text
    try:
        parser.Parse(text, True)
    except (_Refused, expat.ExpatError, UnicodeEncodeError):
        return None
    if not cleaner.drawn:
        return None
    return "".join(cleaner.out)
