"""The web settings pages must offer the same whole-number ranges the server accepts."""

from __future__ import annotations

import re
from pathlib import Path

from search.settings_service import SAVE_RANGES

_SRC = Path(__file__).resolve().parents[3] / "web" / "src"
_SETTINGS = _SRC / "features" / "settings"
_SECTIONS = (_SETTINGS / "fieldModel" / "sections.ts").read_text()

# A number or duration control written as an object, whatever the order of its properties. A
# duration's min and max are in seconds, as the setting is saved.
_NUMBER_KIND = re.compile(r"kind:\s*'(?:number|duration)'\s*[,}]")
_KEY = re.compile(r"key:\s*'(\w+)'")
_PROP = re.compile(r"(\w+):\s*([^,}\s]+)")
_NUMBER_TAG = re.compile(r"<NumberField\b(.*?)/>", re.DOTALL)
_ATTR = re.compile(r"""(\w+)=(?:"([^"]*)"|\{([^}]*)\})""")
# These pass bounds through from elsewhere: the field model's controls, a tag's id range, and a
# duration's range in seconds, turned into the unit shown.
_PASS_THROUGH = {"FieldControl.tsx", "TagField.tsx", "DurationField.tsx"}
_TAG_FIELD_KEY = re.compile(r"\btag\(\s*'(\w+)'")


def _sources() -> list[Path]:
    return [
        path
        for path in sorted(_SRC.rglob("*.ts*"))
        if not re.search(r"\.(test|stories)\.tsx?$", path.name)
    ]


def _number(token: str, *sources: str) -> int:
    if token.replace("_", "").isdigit():
        return int(token.replace("_", ""))
    for source in sources:
        match = re.search(rf"const {token}\s*=\s*([\d_]+);", source)
        if match:
            return int(match.group(1).replace("_", ""))
    raise AssertionError(f"{token} not found")


def _add(ranges: dict[str, tuple[int, int]], key: str, bounds: tuple[int, int]) -> None:
    assert ranges.setdefault(key, bounds) == bounds, f"{key} has two ranges"


def _object_controls(path: Path, ranges: dict[str, tuple[int, int]]) -> None:
    """Every `kind: 'number'` object in *path*: each must give its key, min and max."""
    source = path.read_text()
    for found in _NUMBER_KIND.finditer(source):
        where = f"{path.name} at {found.start()}"
        start = source.rfind("{", 0, found.start())
        end = source.find("}", found.start())
        props = dict(_PROP.findall(source[start + 1 : end]))
        keys = _KEY.findall(source, 0, start)
        assert keys and "min" in props and "max" in props, (
            f"number control not read: {where}"
        )
        if "." in props.get("step", ""):  # a decimal control, not a whole number
            continue
        bounds = (
            _number(props["min"], source, _SECTIONS),
            _number(props["max"], source, _SECTIONS),
        )
        _add(ranges, keys[-1], bounds)


def _jsx_controls(path: Path, ranges: dict[str, tuple[int, int]]) -> None:
    """Every `<NumberField>` in *path* with a fixed setting id: each must give its min and max."""
    if path.name in _PASS_THROUGH:
        return
    source = path.read_text()
    for found in _NUMBER_TAG.finditer(source):
        attrs = {
            name: quoted or braced
            for name, quoted, braced in _ATTR.findall(found.group(1))
        }
        where = f"{path.name} at {found.start()}"
        key = re.fullmatch(r"setting-(\w+)", attrs.get("id", ""))
        assert key and "min" in attrs and "max" in attrs, (
            f"number box not read: {where}"
        )
        bounds = (
            _number(attrs["min"], source, _SECTIONS),
            _number(attrs["max"], source, _SECTIONS),
        )
        _add(ranges, key.group(1), bounds)


def _web_ranges() -> dict[str, tuple[int, int]]:
    ranges: dict[str, tuple[int, int]] = {}
    for path in _sources():
        _object_controls(path, ranges)
        _jsx_controls(path, ranges)
    # A duration box shows its caller's range in seconds, turned into the unit picked.
    duration_source = (_SETTINGS / "controls" / "DurationField.tsx").read_text()
    assert "unitRange(unit, min, max)" in duration_source
    assert "min={range.min}" in duration_source and "max={range.max}" in duration_source
    # A tag field is a whole-number control whose bounds live in TagField.tsx.
    tag_source = (_SETTINGS / "controls" / "TagField.tsx").read_text()
    assert "min={0} max={MAX_ID}" in tag_source
    for key in _TAG_FIELD_KEY.findall(_SECTIONS):
        _add(ranges, key, (0, _number("MAX_ID", tag_source)))
    return ranges


def test_web_whole_number_ranges_equal_save_ranges() -> None:
    web = _web_ranges()
    assert web == SAVE_RANGES
