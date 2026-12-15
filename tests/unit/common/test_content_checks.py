"""Tests for common.content_checks."""

from __future__ import annotations

from PIL import Image

from common.content_checks import (
    is_redaction_dominant,
)
from ocr.provider import is_blank


class TestIsBlank:
    def test_white_image_returns_true(self):
        img = Image.new("L", (100, 100), color=255)
        assert is_blank(img) is True

    def test_rgb_white_image_returns_true(self):
        img = Image.new("RGB", (100, 100), color=(255, 255, 255))
        assert is_blank(img) is True

    def test_near_white_image_below_threshold_returns_true(self):
        img = Image.new("L", (100, 100), color=255)
        # Place 4 dark pixels (below default threshold of 5)
        for i in range(4):
            img.putpixel((i, 0), 0)
        assert is_blank(img) is True

    def test_non_white_image_returns_false(self):
        img = Image.new("L", (100, 100), color=0)
        assert is_blank(img) is False

    def test_image_above_threshold_returns_false(self):
        img = Image.new("L", (100, 100), color=255)
        # Place 10 dark pixels (above default threshold of 5)
        for i in range(10):
            img.putpixel((i, 0), 0)
        assert is_blank(img) is False

    def test_custom_threshold(self):
        img = Image.new("L", (100, 100), color=255)
        for i in range(8):
            img.putpixel((i, 0), 0)
        assert is_blank(img, threshold=5) is False
        assert is_blank(img, threshold=10) is True

    def test_grey_image_not_blank(self):
        img = Image.new("L", (10, 10), color=128)
        assert is_blank(img) is False


class TestIsRedactionDominant:
    def test_whole_text_is_the_marker(self):
        assert is_redaction_dominant("[REDACTED]") is True
        assert is_redaction_dominant("  \n[Name Redacted]\n ") is True

    def test_marker_quoted_inside_real_text_passes(self):
        assert is_redaction_dominant("Dear customer, name is [REDACTED] here.") is False
        assert is_redaction_dominant("[REDACTED] is the account holder") is False

    def test_several_markers_are_not_one_marker(self):
        assert is_redaction_dominant("[REDACTED] [REDACTED]") is False

    def test_empty_and_plain_text(self):
        assert is_redaction_dominant("") is False
        assert is_redaction_dominant("[page one]") is False
