"""Turns document bytes (PDF, PNG, TIFF, ...) into a streamable page source.

Memory is the binding constraint: the daemon runs several documents at once,
each fanning pages across workers, on a memory-capped container. So PDFs are
rasterised straight at ``OCR_MAX_SIDE`` (a quarter of the bytes of a 300 DPI
A4 page) and streamed as temp files, one page loaded at a time; decoding a
50-page scan into one list is what OOM-kills the container.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import tempfile
import threading
from io import BytesIO
from types import TracebackType
from typing import IO

from PIL import Image, ImageSequence

from .born_digital import (
    PROBE_TIMEOUT,
    ProbeError,
    parse_pdfinfo,
    poppler_command,
    run_probe,
)

# pdftoppm writes <prefix>-<page>.png, the page number zero-padded to the width
# of the last one, so lexical order is page order. PNG is lossless like the
# default PPM but far smaller on disk while a large scan's pages wait.
_PDF_PAGE_PREFIX = "page"
_PDF_PAGE_SUFFIX = ".png"

# What poppler (and the C++ runtime under it) prints when an allocation fails,
# lower-cased; stderr is read this many bytes at a time and never kept whole.
_OUT_OF_MEMORY_MARKERS = (b"out of memory", b"bad_alloc")
_MARKER_OVERLAP = max(len(m) for m in _OUT_OF_MEMORY_MARKERS) - 1
_STDERR_CHUNK_BYTES = 4096

# Decoded size an image (or one frame) may take, judged from its header before
# any pixel is decoded; the decode plus the copies made to turn and convert it
# come to about twice this. An A3 colour scan at 600 DPI is ~280 MB, and a JPEG
# counts at the reduced size it is decoded at.
_MAX_DECODED_BYTES = 512 * 1024 * 1024
# Frames a multi-frame image may have; far beyond any scanned document.
_MAX_FRAMES = 1000

# Modes the provider can thumbnail and PNG-encode as-is.
_PAGE_SAFE_MODES = frozenset({"1", "L", "LA", "P", "RGB", "RGBA"})

# Target mode for the modes PNG cannot hold. Integer greyscale (I, I;16*) is
# rescaled separately in _to_page_mode: a plain convert("L") clips every value
# above 255 to white. F is a best-effort clip; no document scanner emits it.
_PAGE_MODE_TARGETS = {
    "CMYK": "RGB",
    "YCbCr": "RGB",
    "LAB": "RGB",
    "HSV": "RGB",
    "PA": "RGBA",
    "RGBa": "RGBA",
    "La": "LA",
    "F": "L",
}

_EXIF_ORIENTATION = 0x0112
# Orientation value -> the transpose that makes the pixels upright.
_ORIENTATION_TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}

# Rows converted at a time for 16-bit greyscale, which Pillow cannot resize:
# the 32-bit intermediate then stays a strip, not the whole page.
_STRIP_ROWS = 256

# Bytes Pillow holds per pixel: 1 for bilevel and greyscale, 2 for 16-bit
# greyscale, 4 for every other mode. Palette images count as 4 because they are
# converted to RGB(A) at full size before they are shrunk.
_ONE_BYTE_MODES = frozenset({"1", "L"})


class ImageConversionError(Exception):
    """Raised when raw document bytes cannot be decoded into images."""


class PageSource:
    """A sized, page-at-a-time view over a document's pages.

    Backed either by temp-file paths (PDF, multi-frame images), each decoded
    and deleted on load, or by already-decoded images. Use it as a context
    manager so the backing storage is released::

        with open_page_source(content, content_type, ...) as pages:
            for i in range(len(pages)):
                with pages.load_page(i) as image:
                    ...

    Every loaded page is fully in memory, 8-bit, and in a mode the provider can
    resize and PNG-encode. When the source was opened with ``max_side``, no page
    is longer than that on either side.

    ``expected_pages`` is how many pages the document says it has. For a PDF
    that is pdfinfo's count, and ``len()`` falls short of it when pdftoppm
    stopped part-way; for an image the two are always equal.
    """

    def __init__(
        self,
        *,
        paths: list[str] | None = None,
        temp_dir: str | None = None,
        images: list[Image.Image] | None = None,
        expected_pages: int | None = None,
    ) -> None:
        # Exactly one backing is populated.
        self._paths = paths or []
        self._temp_dir = temp_dir
        self._images = images or []
        self.expected_pages = len(self) if expected_pages is None else expected_pages

    def __len__(self) -> int:
        """Return the number of pages, known before any page is loaded."""
        return len(self._images) if self._images else len(self._paths)

    def load_page(self, index: int) -> Image.Image:
        """Load page *index* (0-based) as an image the caller owns and closes.

        A page file is deleted once decoded, so the temp directory drains as
        the document is processed.
        """
        if self._images:
            # A copy, because the caller closes what it loads and the stored
            # image must stay valid.
            return self._images[index].copy()

        path = self._paths[index]
        try:
            with Image.open(path) as handle:
                # copy() detaches the decoded pixels from the file, which is
                # deleted below.
                handle.load()
                image = handle.copy()
        finally:
            # Delete eagerly so disk usage tracks only the unprocessed pages.
            try:
                os.remove(path)
            except OSError:
                pass
        return image

    def close(self) -> None:
        """Release the temp directory or the held images; idempotent, never raises."""
        if self._temp_dir is not None:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None
            self._paths = []
        for image in self._images:
            try:
                image.close()
            except OSError:
                pass
        self._images = []

    def __enter__(self) -> PageSource:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def open_page_source(
    content: bytes,
    content_type: str,
    *,
    dpi: int = 300,
    max_side: int | None = None,
    timeout: int | None = None,
    max_pages: int | None = None,
) -> PageSource:
    """Decode raw document bytes into a streamable :class:`PageSource`.

    PDFs are rasterised one temp file per page and multi-frame images are
    split into frames; other images are decoded in memory.

    Args:
        dpi: PDF rendering resolution; still passed to poppler when *max_side*
            sets the output size.
        max_side: Scale each page so its longer side is at most this many pixels
            (PDFs via ``pdftoppm -scale-to``, an int because
            ``size=(max_side, None)`` would only fix the width; images are only
            ever shrunk). ``None`` leaves images at their size.
        timeout: Seconds before ``pdftoppm`` is killed; ``None`` means no limit.
        max_pages: Refuse a PDF or multi-frame image whose page or frame count
            is above this before any page is rendered; ``None`` or ``0`` means
            no limit.

    Raises:
        ImageConversionError: The bytes cannot be decoded or rasterised, a PDF or
            multi-frame image is over *max_pages*, a PDF renders no page, or an
            image is above the pixel, decoded-size or frame cap.
    """
    if "pdf" in content_type.lower():
        return _pdf_to_page_source(
            content, dpi=dpi, max_side=max_side, timeout=timeout, max_pages=max_pages
        )

    try:
        img = Image.open(BytesIO(content))
        _check_pixel_cap(img)
        frames = getattr(img, "n_frames", 1)
        # An MPO's extra frames are previews or depth maps of its one picture.
        if frames > 1 and img.format != "MPO":
            if frames > _MAX_FRAMES:
                raise ImageConversionError(
                    f"Unable to open image: {frames} frames is too many "
                    f"(limit {_MAX_FRAMES})"
                )
            if max_pages and frames > max_pages:
                raise ImageConversionError(
                    f"Image has {frames} frames, over the limit of {max_pages}"
                )
            # Stream frames like PDF pages: decoding all of a 100-page 300-DPI
            # TIFF at once is ~2.6 GB.
            img.close()
            return _multiframe_to_page_source(content, max_side)
        if max_side is not None:
            # JPEG decodes at a reduced size; a no-op for other formats.
            img.draft(None, (max_side, max_side))
        _check_decoded_size(img)
        upright = _apply_exif_orientation(img)
        page = _normalise(upright, max_side)
        page.load()
        for source in (upright, img):
            if page is not source:
                source.close()
        return PageSource(images=[page])
    except (ImageConversionError, MemoryError):
        raise
    except Exception as e:
        raise _undecodable(e) from e


def _undecodable(exc: Exception) -> ImageConversionError:
    """Wrap a decode failure so the worker error-tags the document.

    Pillow's decoders raise almost any exception on damaged input (a bad TIFF
    tag gives a TypeError, a cut-off GIF an IndexError or KeyError). Left
    unwrapped, one escapes the worker, the pre-tag stays, and the document is
    re-downloaded and re-decoded every poll.
    """
    return ImageConversionError(f"Unable to open image: {exc!r}")


def _check_pixel_cap(image: Image.Image) -> None:
    """Refuse an image above Pillow's pixel cap, judged from its header alone.

    Pillow itself only refuses above twice the cap and warns below that, which
    still leaves room for a decode too large for the container.
    """
    limit = Image.MAX_IMAGE_PIXELS
    width, height = image.size
    if limit is not None and width * height > limit:
        raise ImageConversionError(
            f"Unable to open image: {width}x{height} pixels is too large (limit {limit})"
        )


def _check_decoded_size(image: Image.Image) -> None:
    """Refuse an image whose decoded pixels would exceed :data:`_MAX_DECODED_BYTES`."""
    width, height = image.size
    mode = image.mode
    if mode in _ONE_BYTE_MODES:
        per_pixel = 1
    elif mode.startswith("I;16"):
        per_pixel = 2
    else:
        per_pixel = 4
    decoded = width * height * per_pixel
    if decoded > _MAX_DECODED_BYTES:
        raise ImageConversionError(
            f"Unable to open image: {width}x{height} {mode} decodes to "
            f"{decoded} bytes, too large (limit {_MAX_DECODED_BYTES})"
        )


def _apply_exif_orientation(image: Image.Image) -> Image.Image:
    """Return *image* itself, or a rotated/flipped copy when EXIF says it is not upright."""
    # Loaded first: Pillow turns a TIFF upright itself on load and drops its tag.
    # Outside the try so a decode failure is not mistaken for junk EXIF.
    image.load()
    try:
        orientation = image.getexif().get(_EXIF_ORIENTATION, 1)
    except (SyntaxError, ValueError, struct.error):
        # A junk EXIF block means "upright", not an undecodable image.
        return image
    method = _ORIENTATION_TRANSPOSE.get(orientation)
    # Not ImageOps.exif_transpose: it re-writes the EXIF block, which a damaged tag breaks.
    return image.transpose(method) if method is not None else image


def _to_page_mode(image: Image.Image) -> Image.Image:
    """Return *image* itself when it is page-safe, else a converted new image.

    16- and 32-bit greyscale is rescaled to 8 bits (65535 → 255) rather than
    clipped; colour spaces PNG cannot hold become RGB/RGBA/LA. The caller closes
    the result only when it is not *image*.
    """
    mode = image.mode
    if mode in _PAGE_SAFE_MODES:
        return image
    if mode == "I" or mode.startswith("I;16"):
        # point() only accepts I and native I;16 — widen I;16B/L/N first.
        return _sixteen_bit_to_l(image)
    return image.convert(_PAGE_MODE_TARGETS.get(mode, "RGB"))


def _sixteen_bit_to_l(image: Image.Image) -> Image.Image:
    """Rescale integer greyscale to 8 bits a strip of rows at a time."""
    result = Image.new("L", image.size)
    for top in range(0, image.height, _STRIP_ROWS):
        box = (0, top, image.width, min(top + _STRIP_ROWS, image.height))
        with image.crop(box) as strip:
            wide = strip.convert("I")
            with wide, wide.point(lambda v: v / 257) as scaled:
                with scaled.convert("L") as narrow:
                    result.paste(narrow, (0, top))
    return result


def _fit_to_side(image: Image.Image, max_side: int | None) -> Image.Image:
    """Return *image* itself, or a shrunk new image if a side exceeds *max_side*."""
    if max_side is None or max(image.size) <= max_side:
        return image
    scale = max_side / max(image.size)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    source = image
    # Nearest sampling would drop the thin strokes of a bilevel or palette scan.
    if image.mode == "1":
        source = image.convert("L")
    elif image.mode == "P":
        source = image.convert("RGBA" if "transparency" in image.info else "RGB")
    try:
        # reducing_gap does most of the shrink with a cheap integer reduce, as
        # Image.thumbnail does.
        return source.resize(size, reducing_gap=2.0)
    finally:
        if source is not image:
            source.close()


def _normalise(image: Image.Image, max_side: int | None) -> Image.Image:
    """Convert *image* to a page-safe mode and fit it to *max_side*.

    May return *image* itself; any intermediate bitmap is closed.
    """
    if image.mode in ("I", "F"):
        # These resize fine, so shrink before the 8-bit conversion, not after.
        shrunk = _fit_to_side(image, max_side)
        page = _to_page_mode(shrunk)
        if shrunk is not image and shrunk is not page:
            shrunk.close()
        return page
    page = _to_page_mode(image)
    fitted = _fit_to_side(page, max_side)
    if page is not image and fitted is not page:
        page.close()
    return fitted


def _multiframe_to_page_source(content: bytes, max_side: int | None) -> PageSource:
    """Write each frame of a multi-frame image to a temp PNG for on-demand loading.

    The returned :class:`PageSource` owns the temp directory; on failure it is
    removed before the error propagates.
    """
    temp_dir = tempfile.mkdtemp(prefix="paperless-ocr-tiff-")
    paths: list[str] = []
    try:
        with Image.open(BytesIO(content)) as img:
            for frame_index, frame in enumerate(ImageSequence.Iterator(img)):
                _check_pixel_cap(frame)
                _check_decoded_size(frame)
                page = _normalise(frame, max_side)
                path = os.path.join(temp_dir, f"frame-{frame_index:04d}.png")
                page.save(path, format="PNG")
                if page is not frame:
                    page.close()
                paths.append(path)
    except (ImageConversionError, MemoryError):
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise _undecodable(exc) from exc
    return PageSource(paths=paths, temp_dir=temp_dir)


def _pdf_to_page_source(
    content: bytes,
    *,
    dpi: int,
    max_side: int | None,
    timeout: int | None,
    max_pages: int | None,
) -> PageSource:
    """Rasterise a PDF to per-page temp files and wrap them in a PageSource.

    pdfinfo counts the pages first; pdftoppm then renders them quietly (``-q``)
    under the poppler memory cap, its error output scanned for an out-of-memory
    report and otherwise discarded. Its exit status is not trusted: a killed or failing
    pdftoppm still leaves the pages it finished, so the source reports them
    against ``expected_pages``. The returned :class:`PageSource` owns the temp
    directory; on failure it is removed before the error propagates.

    Raises:
        ImageConversionError: pdfinfo or pdftoppm cannot run or times out, the
            PDF reports no pages or more than *max_pages*, pdftoppm ran out of
            memory, no page was rendered, or a page was rendered far smaller
            than its size implies.
    """
    temp_dir = tempfile.mkdtemp(prefix="paperless-ocr-")
    try:
        pdf_path = os.path.join(temp_dir, "document.pdf")
        with open(pdf_path, "wb") as fh:
            fh.write(content)
        expected = _pdf_page_count(pdf_path)
        if max_pages and expected > max_pages:
            raise ImageConversionError(
                f"PDF has {expected} pages, over the limit of {max_pages}"
            )
        _run_pdftoppm(
            pdf_path,
            os.path.join(temp_dir, _PDF_PAGE_PREFIX),
            last_page=expected,
            dpi=dpi,
            max_side=max_side,
            timeout=timeout,
        )
        os.remove(pdf_path)
        paths = sorted(
            os.path.join(temp_dir, name)
            for name in os.listdir(temp_dir)
            if name.startswith(_PDF_PAGE_PREFIX + "-")
            and name.endswith(_PDF_PAGE_SUFFIX)
        )
        if not paths:
            raise ImageConversionError(
                f"PDF rasterisation failed: no page rendered of {expected}"
            )
        _check_rendered_sizes(paths, dpi=dpi, max_side=max_side)
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    return PageSource(paths=paths, temp_dir=temp_dir, expected_pages=expected)


def _check_rendered_sizes(paths: list[str], *, dpi: int, max_side: int | None) -> None:
    """Refuse a rendered page far smaller than any real page renders to.

    When the memory cap stops pdftoppm on a page it still exits 0 and writes a
    1x1 white image for it, which would pass for a blank page. With
    ``-scale-to`` every page's long side is *max_side*; without it, the smallest
    page a PDF can have (1 pt) is ``dpi / 72`` pixels.
    """
    smallest = max_side // 2 if max_side is not None else dpi // 72
    for number, path in enumerate(paths, start=1):
        try:
            # Opening reads only the header; no pixel is decoded.
            with Image.open(path) as page:
                width, height = page.size
        except Exception as exc:
            raise ImageConversionError(
                f"PDF rasterisation failed: page {number} is unreadable: {exc!r}"
            ) from exc
        if max(width, height) < smallest:
            raise ImageConversionError(
                f"PDF rasterisation failed: page {number} rendered at "
                f"{width}x{height}, below the {smallest} pixels its size implies"
            )


def _pdf_page_count(pdf_path: str) -> int:
    """Return pdfinfo's page count, refusing a PDF that reports none."""
    try:
        pages, _ = parse_pdfinfo(run_probe(["pdfinfo", pdf_path], PROBE_TIMEOUT))
    except ProbeError as exc:
        raise ImageConversionError(f"PDF rasterisation failed: {exc}") from exc
    if pages <= 0:
        raise ImageConversionError("PDF rasterisation failed: the PDF has no pages")
    return pages


def _run_pdftoppm(
    pdf_path: str,
    out_prefix: str,
    *,
    last_page: int,
    dpi: int,
    max_side: int | None,
    timeout: int | None,
) -> None:
    """Render pages 1..*last_page* to ``<out_prefix>-<page>.png``.

    Raises:
        ImageConversionError: pdftoppm cannot run, times out, or reports
            running out of memory. Under the memory cap it can exit 0 with
            full-size pages that are missing content, but it still says so on
            stderr even with ``-q``.
    """
    cmd = ["pdftoppm", "-q", "-r", str(dpi), "-f", "1", "-l", str(last_page), "-png"]
    if max_side is not None:
        # -scale-to caps the long side; -scale-to-x/-y would fix one axis only.
        cmd += ["-scale-to", str(max_side)]
    cmd += [pdf_path, out_prefix]
    try:
        proc = subprocess.Popen(
            poppler_command(cmd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ImageConversionError(
            f"PDF rasterisation failed: could not run pdftoppm: {exc}"
        ) from exc
    stderr = proc.stderr
    assert stderr is not None
    out_of_memory: list[bool] = []
    # Drained on a thread so a file that makes pdftoppm print without end can
    # neither fill the pipe (stalling it until the timeout) nor fill memory.
    reader = threading.Thread(
        target=lambda: out_of_memory.append(_reports_out_of_memory(stderr)),
        daemon=True,
    )
    reader.start()
    try:
        returncode = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ImageConversionError(
            f"PDF rasterisation failed: pdftoppm timed out after {timeout}s"
        ) from exc
    finally:
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        reader.join(timeout=5)
        stderr.close()
    if returncode in (126, 127):
        raise ImageConversionError("PDF rasterisation failed: could not run pdftoppm")
    # The stderr text itself is never passed on: it can quote the document.
    if any(out_of_memory):
        raise ImageConversionError(
            "PDF rasterisation failed: pdftoppm ran out of memory, so a page "
            "may be incomplete"
        )


def _reports_out_of_memory(stream: IO[bytes]) -> bool:
    """Read *stream* to its end, holding one chunk at a time; True if it reports running out of memory."""
    carry = b""
    found = False
    try:
        while chunk := stream.read(_STDERR_CHUNK_BYTES):
            if not found:
                window = carry + chunk.lower()
                found = any(marker in window for marker in _OUT_OF_MEMORY_MARKERS)
                # Keep enough of the tail to catch a marker split across chunks.
                carry = window[-_MARKER_OVERLAP:]
    except (OSError, ValueError):
        # The pipe was closed under us after a kill; what was read stands.
        pass
    return found
