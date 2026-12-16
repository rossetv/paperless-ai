"""The web settings pages must offer the same whole-number ranges the server accepts."""

from __future__ import annotations

import re
from pathlib import Path

from search.settings_service import SAVE_RANGES

_WEB = Path(__file__).resolve().parents[3] / "web" / "src" / "features" / "settings"
_SECTIONS = (_WEB / "fieldModel" / "sections.ts").read_text()
_TAG_FIELD = (_WEB / "controls" / "TagField.tsx").read_text()

_NUMBER_FIELD = re.compile(
    r"key:\s*'(\w+)'(?:(?!key:).)*?"
    r"control:\s*\{\s*kind:\s*'number',\s*min:\s*(\d[\d_]*),\s*max:\s*(\w+)([^}]*)\}",
    re.DOTALL,
)
_TAG_FIELD_KEY = re.compile(r"\btag\(\s*'(\w+)'")


def _constant(source: str, name: str) -> int:
    match = re.search(rf"const {name}\s*=\s*([\d_]+);", source)
    assert match, f"{name} not found"
    return int(match.group(1).replace("_", ""))


def _web_ranges() -> dict[str, tuple[int, int]]:
    ranges: dict[str, tuple[int, int]] = {}
    for key, low, high, rest in _NUMBER_FIELD.findall(_SECTIONS):
        if "step:" in rest:  # a decimal control, not a whole number
            continue
        value = high.replace("_", "")
        top = int(value) if value.isdigit() else _constant(_SECTIONS, high)
        ranges[key] = (int(low.replace("_", "")), top)
    # A tag field is a whole-number control whose bounds live in TagField.tsx.
    tag_max = _constant(_TAG_FIELD, "MAX_ID")
    assert "min={0} max={MAX_ID}" in _TAG_FIELD
    for key in _TAG_FIELD_KEY.findall(_SECTIONS):
        ranges[key] = (0, tag_max)
    return ranges


def test_web_whole_number_ranges_equal_save_ranges() -> None:
    web = _web_ranges()
    assert web == SAVE_RANGES
