"""Tests for ocr.image_converter."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import warnings
import zlib
from io import BytesIO
from unittest.mock import patch

import pytest
from PIL import Image, ImageOps

import ocr.image_converter as image_converter
from ocr.born_digital import POPPLER_MEMORY_LIMIT
from ocr.image_converter import (
    ImageConversionError,
    PageSource,
    _apply_exif_orientation,
    open_page_source,
)
from ocr.provider import is_blank


def _make_png_bytes(width: int = 10, height: int = 10) -> bytes:
    img = Image.new("RGB", (width, height), color="red")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_tiff_bytes(num_frames: int = 3) -> bytes:
    frames = [Image.new("RGB", (10, 10), color=c) for c in ("red", "green", "blue")]
    buf = BytesIO()
    frames[0].save(
        buf, format="TIFF", save_all=True, append_images=frames[1:num_frames]
    )
    return buf.getvalue()


def _make_jpeg_bytes() -> bytes:
    img = Image.new("RGB", (10, 10), color="blue")
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _load_all(source: PageSource) -> list[Image.Image]:
    """Load every page of a source into a list (for non-PDF, in-memory cases)."""
    return [source.load_page(i) for i in range(len(source))]


class TestBytesToImagesPng:
    def test_png_returns_source_of_one_image(self):
        png_bytes = _make_png_bytes()

        with open_page_source(png_bytes, "image/png") as source:
            assert len(source) == 1
            assert isinstance(source.load_page(0), Image.Image)

    def test_png_image_dimensions_preserved(self):
        png_bytes = _make_png_bytes(width=20, height=30)

        with open_page_source(png_bytes, "image/png") as source:
            assert source.load_page(0).size == (20, 30)

    def test_png_returns_usable_image(self):
        png_bytes = _make_png_bytes()

        with open_page_source(png_bytes, "image/png") as source:
            page = source.load_page(0)
            assert page.size == (10, 10)
            assert page.mode in ("RGB", "RGBA", "L")


class TestBytesToImagesTiff:
    def test_tiff_multi_frame_returns_multiple_images(self):
        tiff_bytes = _make_tiff_bytes(num_frames=3)

        with open_page_source(tiff_bytes, "image/tiff") as source:
            assert len(source) == 3
            for img in _load_all(source):
                assert isinstance(img, Image.Image)

    def test_tiff_each_frame_is_independent(self):
        tiff_bytes = _make_tiff_bytes(num_frames=2)

        with open_page_source(tiff_bytes, "image/tiff") as source:
            assert source.load_page(0) is not source.load_page(1)

    def test_tiff_single_frame_returns_one_image(self):
        img = Image.new("RGB", (10, 10), color="red")
        buf = BytesIO()
        img.save(buf, format="TIFF")
        tiff_bytes = buf.getvalue()

        with open_page_source(tiff_bytes, "image/tiff") as source:
            assert len(source) == 1


class TestBytesToImagesInvalid:
    def test_invalid_bytes_raises_conversion_error(self):
        garbage = b"\x00\x01\x02\x03not-an-image"

        with pytest.raises(ImageConversionError, match="Unable to open image"):
            open_page_source(garbage, "image/png")

    def test_empty_bytes_raises_conversion_error(self):
        empty = b""

        with pytest.raises(ImageConversionError):
            open_page_source(empty, "image/png")


class TestBytesToImagesUnknownType:
    def test_unknown_type_attempts_image_open(self):
        png_bytes = _make_png_bytes()

        with open_page_source(png_bytes, "application/octet-stream") as source:
            # Pillow sniffs the format whatever the content type says.
            assert len(source) == 1
            assert isinstance(source.load_page(0), Image.Image)

    def test_jpeg_content_type(self):
        jpeg_bytes = _make_jpeg_bytes()

        with open_page_source(jpeg_bytes, "image/jpeg") as source:
            assert len(source) == 1
            assert isinstance(source.load_page(0), Image.Image)


class TestContentTypeMatching:
    def test_image_png_routes_to_pillow(self):
        png_bytes = _make_png_bytes()

        with open_page_source(png_bytes, "image/png") as source:
            assert len(source) == 1

    def test_image_tiff_routes_to_pillow(self):
        tiff_bytes = _make_tiff_bytes(num_frames=2)

        with open_page_source(tiff_bytes, "image/tiff") as source:
            assert len(source) >= 2

    @pytest.mark.parametrize(
        "content_type",
        ["Application/PDF", "application/pdf; charset=binary"],
        ids=["upper-case", "with-charset"],
    )
    def test_a_pdf_content_type_in_any_case_or_with_parameters_is_rendered_as_pdf(
        self, fake_poppler, content_type
    ):
        fake_poppler(pages=2, rendered=2)

        with open_page_source(b"%PDF", content_type) as source:
            assert source.expected_pages == 2
        assert fake_poppler.args()  # pdftoppm ran


class TestPageSourceLifecycle:
    """The PageSource contract: known count, lazy loads, owned cleanup."""

    def test_close_releases_in_memory_images(self):
        # close() releases the source's retained images. The image handed to
        # the caller by load_page is an independent copy (so the worker can
        # close it safely), so it stays usable after the source is closed —
        # mirroring the PDF path's no-open-handle contract.
        png_bytes = _make_png_bytes()
        source = open_page_source(png_bytes, "image/png")
        retained = source._images[0]
        page = source.load_page(0)

        source.close()

        # The source's own image is closed; a closed Pillow image raises on
        # any pixel operation.
        with pytest.raises(ValueError, match="closed image"):
            retained.load()
        # The caller's copy is independent and survives the close.
        assert page.size == (10, 10)
        assert page.convert("L").histogram() is not None
        page.close()

    def test_in_memory_load_page_returns_a_caller_owned_copy(self):
        # The worker closes every image it loads in a finally block. If
        # load_page handed back the object retained in _images, that close
        # would invalidate the source's own copy — a second load_page (e.g. a
        # cancelled-future retry) would then get a corrupted, closed image.
        png_bytes = _make_png_bytes()
        source = open_page_source(png_bytes, "image/png")

        first = source.load_page(0)
        first.close()  # mimic _ocr_one_page's finally block

        second = source.load_page(0)
        # The retained source image must survive the caller closing its copy.
        assert second.size == (10, 10)
        assert second.convert("L").histogram() is not None
        source.close()

    def test_close_is_idempotent(self):
        png_bytes = _make_png_bytes()
        source = open_page_source(png_bytes, "image/png")

        source.close()
        source.close()

    def test_pdf_load_page_deletes_temp_file(self, tmp_path):
        # Two real one-pixel PNG files standing in for poppler's output.
        paths = []
        for i in range(2):
            p = tmp_path / f"page-{i}.png"
            Image.new("RGB", (4, 4), color="red").save(p)
            paths.append(str(p))

        source = PageSource(paths=paths, temp_dir=str(tmp_path))

        page = source.load_page(0)

        # Page is usable and the file backing it has been deleted (streamed).
        assert page.size == (4, 4)
        assert not (tmp_path / "page-0.png").exists()
        assert (tmp_path / "page-1.png").exists()
        page.close()
        source.close()

    def test_pdf_loaded_page_survives_source_close(self, tmp_path):
        p = tmp_path / "page-0.png"
        Image.new("RGB", (4, 4), color="blue").save(p)
        source = PageSource(paths=[str(p)], temp_dir=str(tmp_path))

        page = source.load_page(0)
        source.close()  # remove temp dir entirely

        # The loaded image must not depend on the now-deleted file.
        assert page.convert("L").histogram() is not None
        assert page.copy().size == (4, 4)
        page.close()

    def test_pdf_close_removes_temp_dir(self, tmp_path):
        sub = tmp_path / "ocr-temp"
        sub.mkdir()
        (sub / "page-0.png").write_bytes(b"junk")
        source = PageSource(paths=[str(sub / "page-0.png")], temp_dir=str(sub))

        source.close()

        assert not sub.exists()


class TestTiffStreaming:
    """Multi-frame TIFF frames are streamed via temp files, not held in RAM.

    The streaming path mirrors the PDF strategy: each frame is saved to a
    temp PNG file, and the PageSource returns them one at a time from disk,
    so at most PAGE_WORKERS bitmaps are ever resident simultaneously.
    """

    def test_multiframe_tiff_uses_path_backed_page_source(self):
        tiff_bytes = _make_tiff_bytes(num_frames=3)

        with open_page_source(tiff_bytes, "image/tiff") as source:
            assert len(source._paths) == 3
            assert len(source._images) == 0

    def test_multiframe_tiff_all_frames_loadable(self):
        tiff_bytes = _make_tiff_bytes(num_frames=3)

        with open_page_source(tiff_bytes, "image/tiff") as source:
            assert len(source) == 3
            for i in range(len(source)):
                page = source.load_page(i)
                assert isinstance(page, Image.Image)
                assert page.size == (10, 10)
                page.close()

    def test_multiframe_tiff_temp_dir_removed_on_close(self, tmp_path):
        tiff_bytes = _make_tiff_bytes(num_frames=2)

        source = open_page_source(tiff_bytes, "image/tiff")
        temp_dir = source._temp_dir
        assert temp_dir is not None

        source.close()

        import os

        assert not os.path.exists(temp_dir)

    def test_multiframe_tiff_streaming_does_not_hold_all_frames_in_memory(self):
        # After open, the PageSource must hold paths — not decoded Image objects.
        # Holding all decoded frames would OOM-kill a container on large TIFFs.
        tiff_bytes = _make_tiff_bytes(num_frames=3)

        with open_page_source(tiff_bytes, "image/tiff") as source:
            assert source._images == []
            assert len(source._paths) == 3

    @pytest.mark.parametrize("fmt", ["TIFF", "GIF"])
    def test_multiframe_image_over_page_limit_is_refused_before_any_frame_is_decoded(
        self, fmt
    ):
        frames = [Image.new("RGB", (10, 10), color=c) for c in ("red", "green", "blue")]
        content = _encode(frames, fmt)

        with (
            patch.object(image_converter, "_normalise") as normalise,
            pytest.raises(ImageConversionError, match="over the limit of 2"),
        ):
            open_page_source(content, f"image/{fmt.lower()}", max_pages=2)
        normalise.assert_not_called()

    @pytest.mark.parametrize("max_pages", [3, 0])
    def test_multiframe_image_at_page_limit_or_with_no_limit_is_opened(self, max_pages):
        tiff_bytes = _make_tiff_bytes(num_frames=3)

        with open_page_source(tiff_bytes, "image/tiff", max_pages=max_pages) as source:
            assert len(source) == 3

    def test_single_frame_image_stays_in_memory(self):
        # Single-frame images are small; the in-memory path is kept for them
        # to avoid unnecessary temp-file overhead.
        png_bytes = _make_png_bytes()

        with open_page_source(png_bytes, "image/png") as source:
            assert len(source._images) == 1
            assert source._paths == []


def _encode(images: list[Image.Image], fmt: str) -> bytes:
    buf = BytesIO()
    images[0].save(buf, format=fmt, save_all=len(images) > 1, append_images=images[1:])
    return buf.getvalue()


def _sixteen_bit(
    width: int, height: int, ink: int, paper: int, mode: str = "I;16"
) -> Image.Image:
    """A 16-bit greyscale page: an ink stripe on the left, paper elsewhere.

    *mode* "I;16B" saves as a big-endian ("MM") TIFF, which reopens as I;16B.
    """
    img = Image.new(mode, (width, height), paper)
    # Paste a 16-bit tile: an int fill into I;16 writes the low byte twice.
    img.paste(Image.new(mode, (width // 2, height), ink), (0, 0))
    return img


# Little- and big-endian 16-bit TIFFs reopen as different Pillow modes, and only
# I;16 supports point(); the converter must handle both.
_SIXTEEN_BIT_MODES = pytest.mark.parametrize("mode", ["I;16", "I;16B"])


class TestPageModeNormalisation:
    """Every page leaves the converter in a mode the provider can resize and PNG-encode.

    Pillow cannot thumbnail large I;16 images or write I/CMYK/YCbCr/... as PNG,
    so such scans would otherwise fail OCR at the provider.
    """

    @_SIXTEEN_BIT_MODES
    def test_sixteen_bit_single_image_is_scaled_to_8bit_not_clipped(self, mode):
        content = _encode(
            [_sixteen_bit(4, 2, ink=2000, paper=60000, mode=mode)], "TIFF"
        )

        with open_page_source(content, "image/tiff") as source:
            page = source.load_page(0)

        assert page.mode == "L"
        # 2000/257 ≈ 8 and 60000/257 ≈ 233 — a clip to 8 bits would give 255 for both.
        assert page.getpixel((0, 0)) == pytest.approx(8, abs=1)
        assert page.getpixel((3, 0)) == pytest.approx(233, abs=1)

    def test_sixteen_bit_large_scan_survives_provider_resize_and_encode(self):
        # I;16 thumbnail raises "image has wrong mode" once the reduce path kicks in.
        content = _encode([_sixteen_bit(5000, 7000, ink=2000, paper=60000)], "TIFF")

        with open_page_source(content, "image/tiff") as source:
            page = source.load_page(0)

        page.thumbnail((1600, 1600))
        page.save(BytesIO(), format="PNG")

    @_SIXTEEN_BIT_MODES
    def test_sixteen_bit_multiframe_tiff_is_scaled_to_8bit(self, mode):
        frames = [
            _sixteen_bit(4, 2, ink=2000, paper=60000, mode=mode) for _ in range(2)
        ]
        content = _encode(frames, "TIFF")

        with open_page_source(content, "image/tiff") as source:
            pages = _load_all(source)

        assert [p.mode for p in pages] == ["L", "L"]
        assert pages[1].getpixel((0, 0)) == pytest.approx(8, abs=1)
        assert pages[1].getpixel((3, 0)) == pytest.approx(233, abs=1)

    def test_32bit_greyscale_is_scaled_to_8bit(self):
        img = Image.new("I", (2, 1), 60000)
        img.putpixel((0, 0), 0)
        content = _encode([img], "TIFF")

        with open_page_source(content, "image/tiff") as source:
            page = source.load_page(0)

        assert page.mode == "L"
        assert page.getpixel((0, 0)) == 0
        assert page.getpixel((1, 0)) == pytest.approx(233, abs=1)

    @pytest.mark.parametrize(
        ("mode", "fmt", "expected"),
        [("CMYK", "JPEG", "RGB"), ("CMYK", "TIFF", "RGB"), ("LAB", "TIFF", "RGB")],
    )
    def test_colour_spaces_png_cannot_hold_become_rgb(self, mode, fmt, expected):
        content = _encode([Image.new(mode, (4, 4))], fmt)

        with open_page_source(content, "image/" + fmt.lower()) as source:
            page = source.load_page(0)

        assert page.mode == expected
        page.save(BytesIO(), format="PNG")

    def test_cmyk_multiframe_tiff_frames_become_rgb(self):
        content = _encode([Image.new("CMYK", (4, 4)) for _ in range(2)], "TIFF")

        with open_page_source(content, "image/tiff") as source:
            assert [p.mode for p in _load_all(source)] == ["RGB", "RGB"]

    @pytest.mark.parametrize("mode", ["1", "L", "LA", "P", "RGB", "RGBA"])
    def test_png_safe_modes_pass_through(self, mode):
        content = _encode([Image.new(mode, (4, 4))], "PNG")

        with open_page_source(content, "image/png") as source:
            assert source.load_page(0).mode == mode


class TestDecompressionBomb:
    """An image past Pillow's pixel cap is quarantined, not retried every poll."""

    def test_oversized_single_image_raises_conversion_error(self, monkeypatch):
        content = _make_png_bytes(width=100, height=100)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)  # error above 2000 px

        with pytest.raises(ImageConversionError, match="Unable to open image"):
            open_page_source(content, "image/png")

    def test_oversized_later_tiff_frame_raises_and_cleans_temp_dir(self, monkeypatch):
        # Pillow checks each frame on seek(), so the bomb surfaces mid-iteration.
        content = _encode(
            [Image.new("RGB", (10, 10)), Image.new("RGB", (100, 100))], "TIFF"
        )
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
        created: list[str] = []
        real_mkdtemp = tempfile.mkdtemp
        monkeypatch.setattr(
            tempfile,
            "mkdtemp",
            lambda **kw: created.append(real_mkdtemp(**kw)) or created[-1],
        )

        with pytest.raises(ImageConversionError, match="Unable to open image"):
            open_page_source(content, "image/tiff")

        assert created and not os.path.exists(created[0])


def _header_only_png(width: int, height: int) -> bytes:
    """A PNG whose header claims *width* x *height* and carries no pixel data."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", b"")


class TestImagePixelCap:
    """An image above the pixel cap is refused outright, even where Pillow only warns."""

    def test_image_above_cap_but_inside_pillows_hard_limit_is_refused(
        self, monkeypatch
    ):
        # 22000 x 22000 is under twice the 250 MP cap, so Pillow only warns.
        content = _header_only_png(22000, 22000)
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 250_000_000)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with pytest.raises(ImageConversionError, match="too large"):
                open_page_source(content, "image/png", max_side=1600)

    def test_image_at_the_cap_is_accepted(self, monkeypatch):
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)

        with open_page_source(_make_png_bytes(10, 10), "image/png") as source:
            assert len(source) == 1

    def test_tiff_frame_above_cap_is_refused_and_cleans_temp_dir(self, monkeypatch):
        content = _encode(
            [Image.new("RGB", (10, 10)), Image.new("RGB", (40, 40))], "TIFF"
        )
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)  # 1600 px: warn only
        created: list[str] = []
        real_mkdtemp = tempfile.mkdtemp
        monkeypatch.setattr(
            tempfile,
            "mkdtemp",
            lambda **kw: created.append(real_mkdtemp(**kw)) or created[-1],
        )

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with pytest.raises(ImageConversionError, match="too large"):
                open_page_source(content, "image/tiff")

        assert created and not os.path.exists(created[0])


class TestImageMaxSide:
    """Image uploads are scaled to max_side like PDF pages are."""

    @pytest.mark.parametrize(
        ("mode", "expected"),
        [("P", "RGB"), ("1", "L"), ("LA", "LA"), ("RGBA", "RGBA")],
    )
    def test_large_image_in_every_page_safe_mode_can_be_scaled(self, mode, expected):
        content = _encode([Image.new(mode, (300, 200))], "PNG")

        with open_page_source(content, "image/png", max_side=100) as source:
            page = source.load_page(0)

        assert page.size == (100, 67)
        assert page.mode == expected

    def test_shrunk_bilevel_scan_keeps_its_thin_strokes(self):
        img = Image.new("1", (3000, 2000), 1)
        for x in range(0, 3000, 10):
            img.paste(0, (x, 0, x + 1, 2000))
        content = _encode([img], "PNG")

        with open_page_source(content, "image/png", max_side=1000) as source:
            page = source.load_page(0)

        # Averaged strokes give greys; nearest sampling gives only black and white.
        assert sum(page.histogram()[1:255]) > 0

    def test_shrunk_palette_image_with_transparency_keeps_its_alpha(self):
        img = Image.new("P", (300, 200), 0)
        img.putpalette([255, 255, 255, 0, 0, 0])
        img.info["transparency"] = 0
        content = _encode([img], "PNG")

        with open_page_source(content, "image/png", max_side=100) as source:
            page = source.load_page(0)

        assert page.mode == "RGBA"

    def test_sixteen_bit_scan_is_never_widened_to_32_bit_at_full_size(self):
        content = _encode([_sixteen_bit(2000, 1000, ink=2000, paper=60000)], "TIFF")
        widened: list[int] = []
        original = Image.Image.convert

        def spy(self, mode=None, *args, **kwargs):
            if mode == "I":
                widened.append(self.width * self.height)
            return original(self, mode, *args, **kwargs)

        with patch.object(Image.Image, "convert", spy):
            with open_page_source(content, "image/tiff", max_side=500) as source:
                page = source.load_page(0)

        assert page.size == (500, 250) and page.mode == "L"
        assert max(widened) < 2000 * 1000

    def test_32bit_greyscale_is_shrunk_before_it_is_converted(self):
        content = _encode([Image.new("I", (2000, 1000), 60000)], "TIFF")
        converted: list[int] = []
        original = Image.Image.convert

        def spy(self, mode=None, *args, **kwargs):
            converted.append(self.width * self.height)
            return original(self, mode, *args, **kwargs)

        with patch.object(Image.Image, "convert", spy):
            with open_page_source(content, "image/tiff", max_side=500) as source:
                page = source.load_page(0)

        assert page.size == (500, 250) and page.mode == "L"
        assert max(converted) <= 500 * 250

    @pytest.mark.parametrize("fmt", ["PNG", "WEBP"])
    def test_unreadable_exif_block_leaves_the_image_openable(self, fmt):
        buf = BytesIO()
        Image.new("RGB", (30, 20)).save(buf, format=fmt, exif=b"garbage")

        with open_page_source(buf.getvalue(), "image/x") as source:
            assert source.load_page(0).size == (30, 20)

    @pytest.mark.parametrize(
        ("orientation", "size"), [(1, (30, 20)), (6, (20, 30)), (3, (30, 20))]
    )
    def test_exif_orientation_is_applied_to_an_uploaded_photo(self, orientation, size):
        img = Image.new("RGB", (30, 20), "white")
        img.paste("red", (0, 0, 10, 10))
        exif = Image.Exif()
        exif[0x0112] = orientation
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=100, exif=exif)

        with open_page_source(buf.getvalue(), "image/jpeg") as source:
            page = source.load_page(0)

        assert page.size == size
        red_corner = {1: (2, 2), 6: (17, 2), 3: (27, 17)}[orientation]
        assert page.getpixel(red_corner)[0] > 200
        assert page.getpixel(red_corner)[1] < 80

    @pytest.mark.parametrize("fmt", ["PNG", "TIFF"])
    @pytest.mark.parametrize("orientation", [2, 3, 4, 5, 6, 7, 8])
    def test_orientation_pixels_match_pillows_own_transpose(self, orientation, fmt):
        img = Image.effect_noise((30, 20), 80).convert("RGB")
        exif = Image.Exif()
        exif[0x0112] = orientation
        buf = BytesIO()
        img.save(buf, format=fmt, exif=exif)
        expected = ImageOps.exif_transpose(Image.open(BytesIO(buf.getvalue())))

        with open_page_source(buf.getvalue(), "image/x") as source:
            page = source.load_page(0)

        assert page.tobytes() == expected.convert("RGB").tobytes()

    @pytest.mark.parametrize("orientation", [3, 6, 8])
    @pytest.mark.parametrize("compression", [None, "tiff_lzw", "tiff_adobe_deflate"])
    def test_a_tiff_is_turned_upright_once(self, orientation, compression):
        img = Image.effect_noise((30, 20), 80).convert("RGB")
        buf = BytesIO()
        img.save(
            buf,
            format="TIFF",
            compression=compression,
            tiffinfo={0x0112: orientation},
        )
        expected = ImageOps.exif_transpose(Image.open(BytesIO(buf.getvalue())))

        with open_page_source(buf.getvalue(), "image/tiff") as source:
            page = source.load_page(0)

        assert page.size == expected.size
        assert page.tobytes() == expected.convert("RGB").tobytes()

    def test_a_bilevel_group4_tiff_is_turned_upright_once(self):
        img = Image.effect_noise((30, 20), 80).convert("1")
        buf = BytesIO()
        img.save(buf, format="TIFF", compression="group4", tiffinfo={0x0112: 6})
        expected = ImageOps.exif_transpose(Image.open(BytesIO(buf.getvalue())))

        with open_page_source(buf.getvalue(), "image/tiff") as source:
            page = source.load_page(0)

        assert page.size == expected.size == (20, 30)
        assert page.convert("L").tobytes() == expected.convert("L").tobytes()

    def test_a_multi_picture_phone_jpeg_gives_one_upright_page(self):
        stored = Image.new("RGB", (30, 20), "white")
        stored.paste("red", (0, 0, 10, 10))
        preview = Image.new("L", (15, 10)).convert("RGB")
        exif = Image.Exif()
        exif[0x0112] = 6
        buf = BytesIO()
        stored.save(
            buf, format="MPO", save_all=True, append_images=[preview], exif=exif
        )
        assert Image.open(BytesIO(buf.getvalue())).n_frames == 2

        with open_page_source(buf.getvalue(), "image/jpeg", max_side=100) as source:
            assert len(source) == 1
            page = source.load_page(0)

        assert page.size == (20, 30)
        assert page.getpixel((17, 2))[0] > 200
        assert page.getpixel((17, 2))[1] < 80

    def test_a_damaged_exif_tag_does_not_stop_a_rotated_jpeg_opening(self):
        # Orientation 6 plus tag 0x0115 typed ASCII: rewriting this EXIF raises.
        blob = (
            b"Exif\x00\x00MM\x00*\x00\x00\x00\x08\x00\x03\x01\x15\x00\x02\x00\x00\x00\x04Cam\x00"
            b"\x01\x12\x00\x03\x00\x00\x00\x01\x00\x06\x00\x00"
        )
        buf = BytesIO()
        Image.new("RGB", (40, 30), "white").save(buf, format="JPEG", exif=blob)

        with open_page_source(buf.getvalue(), "image/jpeg") as source:
            assert source.load_page(0).size == (30, 40)

    @pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
    def test_large_image_is_scaled_to_max_side_keeping_aspect(self, fmt):
        content = _encode([Image.new("RGB", (3000, 2000))], fmt)

        with open_page_source(content, "image/x", max_side=1600) as source:
            page = source.load_page(0)

        assert max(page.size) == 1600
        assert page.size[1] == pytest.approx(1600 * 2000 / 3000, abs=1)

    def test_large_multiframe_tiff_frames_are_scaled_to_max_side(self):
        content = _encode([Image.new("RGB", (400, 800)) for _ in range(2)], "TIFF")

        with open_page_source(content, "image/tiff", max_side=200) as source:
            sizes = [p.size for p in _load_all(source)]

        assert sizes == [(100, 200), (100, 200)]

    def test_image_within_max_side_is_not_resized(self):
        with open_page_source(
            _make_png_bytes(20, 30), "image/png", max_side=1600
        ) as source:
            assert source.load_page(0).size == (20, 30)

    def test_without_max_side_the_image_keeps_its_size(self):
        content = _make_png_bytes(300, 200)

        with open_page_source(content, "image/png") as source:
            assert source.load_page(0).size == (300, 200)


class TestExifOrientationDecodeErrors:
    def test_a_decode_error_is_not_mistaken_for_junk_exif(self):
        image = Image.new("RGB", (10, 10))

        with patch.object(Image.Image, "load", side_effect=ValueError("bad data")):
            with pytest.raises(ValueError, match="bad data"):
                _apply_exif_orientation(image)


class TestDamagedTiffTags:
    @pytest.mark.parametrize(
        ("tag", "bad_type"),
        [(0x0100, 1), (0x0111, 2)],
        ids=["width-tag-has-the-wrong-type", "strip-offset-tag-has-the-wrong-type"],
    )
    def test_a_tiff_with_a_damaged_header_tag_is_an_image_conversion_error(
        self, tag, bad_type
    ):
        good = _encode([Image.new("RGB", (40, 30))], "TIFF")
        damaged = bytearray(good)
        ifd = struct.unpack("<I", good[4:8])[0]
        for i in range(struct.unpack("<H", good[ifd : ifd + 2])[0]):
            entry = ifd + 2 + 12 * i
            if struct.unpack("<H", good[entry : entry + 2])[0] == tag:
                damaged[entry + 2 : entry + 4] = struct.pack("<H", bad_type)

        assert damaged != good
        with pytest.raises(ImageConversionError):
            open_page_source(bytes(damaged), "image/tiff")


class TestDamagedGif:
    def test_a_damaged_multi_frame_gif_only_ever_fails_as_an_image_conversion_error(
        self,
    ):
        frames = [
            Image.frombytes(
                "L",
                (8, 8),
                bytes(
                    (i * 37 + j * 91 + f * 13) % 256 for i in range(8) for j in range(8)
                ),
            )
            for f in range(3)
        ]
        good = _encode(frames, "GIF")

        for offset in range(len(good)):
            damaged = bytearray(good)
            damaged[offset] = 0xFF
            try:
                with open_page_source(bytes(damaged), "image/gif") as source:
                    for page in range(len(source)):
                        source.load_page(page).close()
            except ImageConversionError:
                pass


_FAKE_PDFINFO = """#!/bin/sh
[ -n "$FAKE_PDFINFO_FAIL" ] && exit 1
echo "Pages:          $FAKE_PAGES"
"""

# Copies a small PNG to <prefix>-<n>.png for n = 1..FAKE_RENDERED, the prefix
# being its last argument, then exits or is killed as configured. FAKE_FLOOD
# bytes of noise go to stderr ahead of FAKE_STDERR.
_FAKE_PDFTOPPM = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_OUT/pdftoppm-args"
[ -n "$FAKE_HANG" ] && exec sleep 30
echo "error output" >&2
[ -n "$FAKE_FLOOD" ] && head -c "$FAKE_FLOOD" /dev/zero | tr '\\0' 'x' >&2
[ -n "$FAKE_STDERR" ] && printf '%s\\n' "$FAKE_STDERR" >&2
for last; do :; done
i=1
while [ "$i" -le "$FAKE_RENDERED" ]; do
  cp "$FAKE_PAGE" "$last-$i.png"
  i=$((i + 1))
done
[ -n "$FAKE_KILLED" ] && kill -KILL $$
exit 0
"""


@pytest.fixture(scope="module")
def fake_poppler_bin(tmp_path_factory):
    """Stand-in pdfinfo/pdftoppm, written once: a new executable's first run is slow on macOS."""
    root = tmp_path_factory.mktemp("fake-poppler")
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for name, script in (("pdfinfo", _FAKE_PDFINFO), ("pdftoppm", _FAKE_PDFTOPPM)):
        path = bin_dir / name
        path.write_text(script)
        path.chmod(0o755)
    Image.new("RGB", (4, 4), "red").save(root / "page.png")
    # A letter page at -scale-to 1600, and the 1x1 white page pdftoppm writes
    # for a page it ran out of memory on.
    Image.new("RGB", (1237, 1600), "red").save(root / "letter.png")
    Image.new("RGB", (1, 1), "white").save(root / "dot.png")
    return bin_dir


@pytest.fixture
def fake_poppler(fake_poppler_bin, tmp_path, monkeypatch):
    """Put the stand-in poppler first on PATH; returns a configure function."""
    monkeypatch.setenv("PATH", f"{fake_poppler_bin}:/usr/bin:/bin")
    monkeypatch.setenv("FAKE_OUT", str(tmp_path))

    def configure(
        *, pages: int, rendered: int, killed: bool = False, page: str = "page"
    ) -> None:
        monkeypatch.setenv("FAKE_PAGE", str(fake_poppler_bin.parent / f"{page}.png"))
        monkeypatch.setenv("FAKE_PAGES", str(pages))
        monkeypatch.setenv("FAKE_RENDERED", str(rendered))
        if killed:
            monkeypatch.setenv("FAKE_KILLED", "1")

    def pdftoppm_args() -> list[str]:
        return (tmp_path / "pdftoppm-args").read_text().split("\n")

    configure.args = pdftoppm_args  # type: ignore[attr-defined]
    return configure


@pytest.fixture
def created_temp_dirs(monkeypatch):
    """Record every directory tempfile.mkdtemp makes during the test."""
    created: list[str] = []
    real_mkdtemp = tempfile.mkdtemp
    monkeypatch.setattr(
        tempfile,
        "mkdtemp",
        lambda **kw: created.append(real_mkdtemp(**kw)) or created[-1],
    )
    return created


class TestPdfRendering:
    def test_every_page_pdfinfo_reports_is_rendered(self, fake_poppler):
        fake_poppler(pages=3, rendered=3)

        with open_page_source(b"%PDF", "application/pdf") as source:
            assert len(source) == 3
            assert source.expected_pages == 3
            assert source.load_page(2).size == (4, 4)

    def test_pdftoppm_runs_quietly_at_the_requested_size(self, fake_poppler):
        fake_poppler(pages=2, rendered=2, page="letter")

        with open_page_source(b"%PDF", "application/pdf", dpi=150, max_side=1600):
            pass

        args = fake_poppler.args()
        assert "-q" in args
        assert args[args.index("-r") + 1] == "150"
        # -scale-to caps the long side; -scale-to-x would fix the width only.
        assert args[args.index("-scale-to") + 1] == "1600"
        assert args[args.index("-l") + 1] == "2"

    def test_poppler_error_output_is_not_passed_on(self, fake_poppler, capfd):
        fake_poppler(pages=1, rendered=1)

        with open_page_source(b"%PDF", "application/pdf"):
            pass

        assert capfd.readouterr().err == ""

    def test_poppler_children_run_under_the_memory_cap(self, fake_poppler, monkeypatch):
        fake_poppler(pages=1, rendered=1)
        launched: list[list[str]] = []
        real_popen = subprocess.Popen

        def spy(cmd, *args, **kwargs):
            assert "preexec_fn" not in kwargs
            launched.append(list(cmd))
            return real_popen(cmd, *args, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", spy)

        with open_page_source(b"%PDF", "application/pdf"):
            pass

        assert [cmd[4] for cmd in launched] == ["pdfinfo", "pdftoppm"]
        for cmd in launched:
            assert cmd[:2] == ["sh", "-c"]
            assert "ulimit -v" in cmd[2]
            assert cmd[3] == str(POPPLER_MEMORY_LIMIT // 1024)
            # The PDF path is an argument of its own, never part of the script.
            assert any(arg.endswith("document.pdf") for arg in cmd[5:])
            assert "document.pdf" not in cmd[2]

    def test_a_pdf_over_the_page_limit_is_refused_before_any_page_renders(
        self, fake_poppler, created_temp_dirs
    ):
        fake_poppler(pages=5, rendered=5)

        with pytest.raises(ImageConversionError, match="5 pages"):
            open_page_source(b"%PDF", "application/pdf", max_pages=3)

        with pytest.raises(FileNotFoundError):
            fake_poppler.args()  # pdftoppm was never started
        assert created_temp_dirs and not os.path.exists(created_temp_dirs[0])

    @pytest.mark.parametrize("max_pages", [0, None, 5])
    def test_a_pdf_within_or_without_a_page_limit_renders(
        self, fake_poppler, max_pages
    ):
        fake_poppler(pages=5, rendered=5)

        with open_page_source(
            b"%PDF", "application/pdf", max_pages=max_pages
        ) as source:
            assert len(source) == 5

    def test_a_render_stopped_part_way_reports_the_pages_it_is_missing(
        self, fake_poppler
    ):
        fake_poppler(pages=5, rendered=2, killed=True)

        with open_page_source(b"%PDF", "application/pdf") as source:
            assert len(source) == 2
            assert source.expected_pages == 5

    def test_a_render_with_no_page_is_an_error_and_cleans_up(
        self, fake_poppler, created_temp_dirs
    ):
        fake_poppler(pages=4, rendered=0, killed=True)

        with pytest.raises(ImageConversionError, match="no page rendered"):
            open_page_source(b"%PDF", "application/pdf")

        assert created_temp_dirs and not os.path.exists(created_temp_dirs[0])

    @pytest.mark.parametrize(
        ("dpi", "max_side"), [(300, 1600), (300, None)], ids=["scaled", "unscaled"]
    )
    def test_a_page_rendered_far_smaller_than_its_size_implies_is_an_error(
        self, fake_poppler, created_temp_dirs, dpi, max_side
    ):
        # pdftoppm exits 0 and writes a 1x1 white page when the memory cap stops
        # it on that page; taken as a page it would read as blank.
        fake_poppler(pages=1, rendered=1, page="dot")

        with pytest.raises(ImageConversionError, match="1x1"):
            open_page_source(b"%PDF", "application/pdf", dpi=dpi, max_side=max_side)

        assert created_temp_dirs and not os.path.exists(created_temp_dirs[0])

    @pytest.mark.skipif(
        shutil.which("pdftoppm") is None or shutil.which("pdfinfo") is None,
        reason="poppler-utils not installed",
    )
    @pytest.mark.parametrize("size_pt", [(612, 792), (1, 1), (3000, 30)])
    def test_a_real_blank_page_of_any_size_renders_as_a_blank_page(self, size_pt):
        buf = BytesIO()
        Image.new("RGB", size_pt, "white").save(buf, format="PDF", resolution=72)

        with open_page_source(
            buf.getvalue(), "application/pdf", dpi=300, max_side=1600
        ) as source:
            with source.load_page(0) as page:
                assert max(page.size) == 1600
                assert is_blank(page)

    def test_a_pdf_that_reports_no_pages_is_an_error(self, fake_poppler):
        fake_poppler(pages=0, rendered=0)

        with pytest.raises(ImageConversionError, match="no pages"):
            open_page_source(b"%PDF", "application/pdf")

        with pytest.raises(FileNotFoundError):
            fake_poppler.args()  # pdftoppm was never started

    def test_a_pdf_pdfinfo_cannot_read_is_an_error(self, fake_poppler, monkeypatch):
        fake_poppler(pages=1, rendered=1)
        monkeypatch.setenv("FAKE_PDFINFO_FAIL", "1")

        with pytest.raises(ImageConversionError, match="pdfinfo"):
            open_page_source(b"%PDF", "application/pdf")

    def test_missing_pdftoppm_is_an_error(
        self, fake_poppler, fake_poppler_bin, tmp_path, monkeypatch, created_temp_dirs
    ):
        fake_poppler(pages=1, rendered=1)
        only_pdfinfo = tmp_path / "only-pdfinfo"
        only_pdfinfo.mkdir()
        (only_pdfinfo / "pdfinfo").symlink_to(fake_poppler_bin / "pdfinfo")
        # The converter's shell wrapper is the only other tool needed; leaving
        # /usr/bin on PATH would find a real pdftoppm wherever poppler is installed.
        sh = shutil.which("sh")
        assert sh
        (only_pdfinfo / "sh").symlink_to(sh)
        monkeypatch.setenv("PATH", str(only_pdfinfo))

        with pytest.raises(ImageConversionError, match="pdftoppm"):
            open_page_source(b"%PDF", "application/pdf")

        assert created_temp_dirs and not os.path.exists(created_temp_dirs[0])

    def test_a_pdftoppm_timeout_is_an_error_and_cleans_up(
        self, fake_poppler, monkeypatch, created_temp_dirs
    ):
        fake_poppler(pages=1, rendered=1)
        monkeypatch.setenv("FAKE_HANG", "1")

        with pytest.raises(ImageConversionError, match="timed out"):
            open_page_source(b"%PDF", "application/pdf", timeout=0.3)  # type: ignore[arg-type]

        assert created_temp_dirs and not os.path.exists(created_temp_dirs[0])

    @pytest.mark.parametrize(
        "message",
        [
            "Out of memory",
            "Syntax Error: OUT OF MEMORY in image",
            "terminate called after throwing an instance of 'std::bad_alloc'",
        ],
    )
    def test_a_full_size_page_from_a_render_that_ran_out_of_memory_is_an_error(
        self, fake_poppler, monkeypatch, created_temp_dirs, message
    ):
        # Under the memory cap pdftoppm can exit 0 with a full-size page that
        # is missing content; only its stderr says so.
        fake_poppler(pages=1, rendered=1, page="letter")
        monkeypatch.setenv("FAKE_STDERR", f"{message} near quoted-document-text")

        with pytest.raises(ImageConversionError, match="out of memory") as caught:
            open_page_source(b"%PDF", "application/pdf", dpi=300, max_side=1600)

        assert "quoted-document-text" not in str(caught.value)
        assert created_temp_dirs and not os.path.exists(created_temp_dirs[0])

    def test_endless_error_output_neither_stalls_the_render_nor_hides_running_out_of_memory(
        self, fake_poppler, monkeypatch
    ):
        # Far more than a pipe holds: left undrained, pdftoppm would block
        # until the timeout.
        fake_poppler(pages=1, rendered=1, page="letter")
        # Sized so the marker straddles two reads.
        monkeypatch.setenv("FAKE_FLOOD", str(4 * 1024 * 1024 - 20))

        with open_page_source(
            b"%PDF", "application/pdf", max_side=1600, timeout=20
        ) as source:
            assert len(source) == 1

        monkeypatch.setenv("FAKE_STDERR", "Out of memory")
        with pytest.raises(ImageConversionError, match="out of memory"):
            open_page_source(b"%PDF", "application/pdf", max_side=1600, timeout=20)

    @pytest.mark.skipif(
        shutil.which("pdftoppm") is None or shutil.which("pdfinfo") is None,
        reason="poppler-utils not installed",
    )
    def test_a_real_pdf_renders_every_page_in_page_order(self):
        # Eleven pages so that page 10 must sort after page 2.
        widths = [10 * (n + 1) for n in range(11)]
        pages = [Image.new("RGB", (w, 30), "white") for w in widths]
        buf = BytesIO()
        pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:])

        with open_page_source(buf.getvalue(), "application/pdf", dpi=72) as source:
            assert source.expected_pages == 11
            rendered = []
            for n in range(len(source)):
                with source.load_page(n) as page:
                    rendered.append(page.width)

        assert rendered == widths


class TestDecodedSizeCap:
    """An image whose decoded pixels would outgrow memory is refused from its header."""

    @pytest.mark.parametrize(
        ("mode", "refused"), [("RGB", True), ("RGBA", True), ("L", False)]
    )
    def test_the_cap_counts_the_bytes_each_mode_decodes_to(
        self, monkeypatch, mode, refused
    ):
        # 10x10 is 400 bytes in RGB/RGBA (held as 4 per pixel), 100 in L.
        monkeypatch.setattr(image_converter, "_MAX_DECODED_BYTES", 200)
        content = _encode([Image.new(mode, (10, 10))], "PNG")

        if refused:
            with pytest.raises(ImageConversionError, match="too large"):
                open_page_source(content, "image/png")
        else:
            with open_page_source(content, "image/png") as source:
                assert len(source) == 1

    def test_a_jpeg_counts_at_the_reduced_size_it_decodes_at(self, monkeypatch):
        # 64x64 RGB is 16 KiB at full size; drafted to 16x16 it is 1 KiB.
        monkeypatch.setattr(image_converter, "_MAX_DECODED_BYTES", 4096)
        content = _encode([Image.new("RGB", (64, 64), "blue")], "JPEG")

        with open_page_source(content, "image/jpeg", max_side=16) as source:
            assert len(source) == 1
        with pytest.raises(ImageConversionError, match="too large"):
            open_page_source(content, "image/jpeg")

    def test_an_oversized_later_frame_is_refused_and_cleans_up(
        self, monkeypatch, created_temp_dirs
    ):
        monkeypatch.setattr(image_converter, "_MAX_DECODED_BYTES", 1000)
        content = _encode(
            [Image.new("RGB", (10, 10)), Image.new("RGB", (20, 20))], "TIFF"
        )

        with pytest.raises(ImageConversionError, match="too large"):
            open_page_source(content, "image/tiff")

        assert created_temp_dirs and not os.path.exists(created_temp_dirs[0])


class TestFrameCap:
    def test_an_image_with_more_frames_than_the_cap_is_refused(self, monkeypatch):
        monkeypatch.setattr(image_converter, "_MAX_FRAMES", 2)

        with pytest.raises(ImageConversionError, match="frames"):
            open_page_source(_make_tiff_bytes(num_frames=3), "image/tiff")

    def test_an_image_at_the_frame_cap_is_accepted(self, monkeypatch):
        monkeypatch.setattr(image_converter, "_MAX_FRAMES", 3)

        with open_page_source(_make_tiff_bytes(num_frames=3), "image/tiff") as source:
            assert len(source) == 3
            assert source.expected_pages == 3


class TestUnexpectedDecoderErrors:
    """Any error a decoder raises on damaged bytes takes the normal error path."""

    @pytest.mark.parametrize(
        ("content", "plugin", "error"),
        [
            (_make_png_bytes(), "PngImagePlugin.PngImageFile", KeyError),
            (
                _make_tiff_bytes(num_frames=2),
                "TiffImagePlugin.TiffImageFile",
                UnboundLocalError,
            ),
        ],
        ids=["single-image", "multi-frame"],
    )
    def test_a_decoder_error_of_any_kind_is_an_image_conversion_error(
        self, monkeypatch, created_temp_dirs, content, plugin, error
    ):
        module_name, class_name = plugin.split(".")

        def fail(self):
            raise error("damaged")

        monkeypatch.setattr(
            getattr(sys.modules[f"PIL.{module_name}"], class_name), "load", fail
        )

        with pytest.raises(ImageConversionError, match="Unable to open image"):
            open_page_source(content, "image/png")

        assert all(not os.path.exists(d) for d in created_temp_dirs)

    def test_running_out_of_memory_is_not_mistaken_for_a_damaged_image(
        self, monkeypatch
    ):
        content = _make_png_bytes()

        def out_of_memory(self):
            raise MemoryError

        monkeypatch.setattr(Image.Image, "load", out_of_memory)

        with pytest.raises(MemoryError):
            open_page_source(content, "image/png")
