"""Clean a model-written SVG down to plain drawing.

The model writes the SVG from document text anyone can mail the owner, so it
is hostile input. :func:`sanitize_svg` parses it with entity declarations,
DOCTYPEs and external entities refused, keeps only allow-listed drawing
elements and presentational attributes, and writes a fresh document from
them: no script, event handler, foreignObject, style, link, image, external
or ``data:`` reference survives, and a reference may point only inside the
drawing (``#id``).
"""

from __future__ import annotations

import re
from typing import NoReturn
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

MAX_SVG_CHARS = 200_000
MAX_ELEMENTS = 4_000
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
        "marker",
        "pattern",
        "symbol",
        "use",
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
        "use",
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
        "marker-start",
        "marker-mid",
        "marker-end",
        "markerWidth",
        "markerHeight",
        "markerUnits",
        "refX",
        "refY",
        "orient",
        "patternUnits",
        "patternContentUnits",
        "patternTransform",
        "vector-effect",
        "shape-rendering",
        "role",
        "aria-label",
        "aria-hidden",
        "href",
    }
)
_MAX_ATTRIBUTE_CHARS = 20_000
_LOCAL_REF = re.compile(r"#[A-Za-z_][\w.\-]*")
_LOCAL_URL = re.compile(r"url\(\s*(['\"]?)#[A-Za-z_][\w.\-]*\1\s*\)", re.IGNORECASE)
_SCHEME = re.compile(r"(?:javascript|vbscript|data|file|https?):", re.IGNORECASE)
# Spaces and control characters a browser skips inside a scheme name.
_SKIPPED = re.compile(r"[\s\x00-\x1f\x7f]+")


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
    if local == "href" and namespace in ("", _XLINK_NS):
        ref = value.strip()
        if not _LOCAL_REF.fullmatch(ref):
            return None
        return ("xlink:href" if namespace else "href"), ref
    if namespace or local not in _ATTRIBUTES:
        return None
    return (local, value) if _safe_value(value) else None


class _Cleaner:
    def __init__(self) -> None:
        self.out: list[str] = []
        # The open elements: each one's local name, or None when dropped.
        self.open: list[str | None] = []
        self.elements = 0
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
        if root and not kept:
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
            if pair is not None:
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
    or :data:`MAX_ELEMENTS`, does not parse, has a DOCTYPE or an entity, has a
    root other than ``svg``, or draws nothing once cleaned.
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
    except (_Refused, expat.ExpatError):
        return None
    if not cleaner.drawn:
        return None
    return "".join(cleaner.out)
