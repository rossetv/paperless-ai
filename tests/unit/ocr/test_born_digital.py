import os
import resource
import subprocess
import sys
from unittest.mock import patch

import pytest
import structlog.testing
from ocr.born_digital import (
    POPPLER_MEMORY_LIMIT,
    ProbeError,
    _ProbeSignals,
    _count_mangled_ligatures,
    _has_glyphless,
    _parse_char_counts,
    _parse_max_coverage,
    classify_original,
    parse_pdfinfo,
    run_probe,
)
from tests.helpers.factories import make_settings

# A4 page area in square inches (595.32 x 841.92 pts / 72), the fixture PDFs' size.
_A4_AREA_SQ_IN = (595.32 / 72) * (841.92 / 72)


PDFINFO = "Title:  x\nPages:          2\nPage size:      595.32 x 841.92 pts (A4)\n"


def test_parse_pdfinfo_pages_and_area():
    pages, area = parse_pdfinfo(PDFINFO)
    assert pages == 2
    assert area == pytest.approx(_A4_AREA_SQ_IN, rel=1e-3)


def test_parse_pdfinfo_missing_pages_raises():
    with pytest.raises(ProbeError):
        parse_pdfinfo("Page size: 595 x 841 pts\n")


def test_parse_pdfinfo_garbled_page_size_raises_probe_error():
    # "1.2.3" matches the [\d.]+ regex but float() rejects it -> must not
    # escape as an uncaught ValueError; fail CLOSED via ProbeError.
    with pytest.raises(ProbeError):
        parse_pdfinfo("Pages:          2\nPage size:      1.2.3 x 841.92 pts (A4)\n")


def test_char_counts_expect_n_plus_one_segments():
    # pdftotext appends a trailing \f -> 2 pages -> "aaa\fbbbbb\f" -> 3 segments
    assert _parse_char_counts("aaa\fbbbbb\f", 2) == [3, 5]


def test_char_counts_textless_last_page_is_zero():
    assert _parse_char_counts("aaa\f\f", 2) == [3, 0]  # page 2 textless, not dropped


def test_char_counts_too_few_segments_raises():
    with pytest.raises(ProbeError):
        _parse_char_counts("one page\f", 3)


def test_char_counts_embedded_formfeed_raises():
    # a \f inside extracted text yields > N+1 segments -> misalignment -> fail safe
    with pytest.raises(ProbeError):
        _parse_char_counts("a\fb\fc\f", 2)  # 4 segments, expected 3


PDFIMAGES = (
    "page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi size ratio\n"
    "--------------------------------------------------------------------------------\n"
    "   1     0 image    1654  2339  gray    1   8  image  no        10  0   200   200 1.2M 12%\n"
    "   1     1 image     300   300  rgb     3   8  image  no        11  0   200   200  12K  5%\n"
)


def test_parse_max_coverage_takes_largest_image_per_page():
    area = _A4_AREA_SQ_IN
    cov = _parse_max_coverage(PDFIMAGES, area)
    assert cov[1] == pytest.approx(1.0, abs=0.05)  # largest image ~ full page


# PDFIMAGES saturates to 1.0 on its first row, so it cannot tell max from sum.
# Here two page-1 images each cover ~0.5 of the page: max gives ~0.5, a sum
# would give ~1.0.
PDFIMAGES_TWO_HALF_COVERAGE_IMAGES = (
    "page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi size ratio\n"
    "--------------------------------------------------------------------------------\n"
    "   1     0 image    1654  1170  gray    1   8  image  no        10  0   200   200 1.2M 12%\n"
    "   1     1 image    1654  1170  gray    1   8  image  no        11  0   200   200 1.2M 12%\n"
)


def test_parse_max_coverage_is_max_not_sum():
    area = _A4_AREA_SQ_IN
    cov = _parse_max_coverage(PDFIMAGES_TWO_HALF_COVERAGE_IMAGES, area)
    assert cov[1] == pytest.approx(0.5, abs=0.05)


def test_parse_max_coverage_no_images_is_empty():
    header = PDFIMAGES.split("\n", 2)[0] + "\n" + "-" * 40 + "\n"
    assert _parse_max_coverage(header, page_area=96.0) == {}


def test_parse_max_coverage_zero_ppi_row_still_marks_page_imaged():
    # A raster drawn with a degenerate CTM reports x/y-ppi 0: no measurable
    # coverage, but the page still CARRIES a raster. It must appear in the map
    # (at 0.0) because classify_original's blank-page exemption keys off "page
    # has any image row" -- dropping it would let a textless page with such an
    # image read as blank and skip.
    header = PDFIMAGES.split("\n", 2)[0] + "\n" + "-" * 40 + "\n"
    zero_ppi = header + (
        "   2     0 image     100   100  rgb     3   8  image  no        12  0     0     0  1K  5%\n"
    )
    assert _parse_max_coverage(zero_ppi, _A4_AREA_SQ_IN) == {2: 0.0}


def test_parse_max_coverage_inline_image_row_parses():
    # poppler prints an inline image (BI...EI) as `[inline]` and a non-Ref
    # image object as `[none]`: one token in the two-token "object ID" column,
    # so the row has 15 fields, not 16. The ppi columns must be read from the
    # right; a fixed left index lands on the size column ("16B") and fails every
    # such PDF closed to OCR. Row measured with poppler 26.03: a 4x4 inline logo
    # drawn at 40x40 pt reports 7x7 ppi -> ~0.3% of A4, well below the 1.0 clamp
    # so the assertion is sensitive to the parsed value.
    header = PDFIMAGES.split("\n", 2)[0] + "\n" + "-" * 40 + "\n"
    rows = header + (
        "   1     0 image       4     4  gray    1   8  image  no   [inline]       7     7   16B 100%\n"
        "   2     1 image       4     4  gray    1   8  image  no   [none]         7     7   16B 100%\n"
    )
    cov = _parse_max_coverage(rows, _A4_AREA_SQ_IN)
    expected = (4 / 7) * (4 / 7) / _A4_AREA_SQ_IN  # ~0.0034
    assert cov == {
        1: pytest.approx(expected, rel=1e-3),
        2: pytest.approx(expected, rel=1e-3),
    }


def test_parse_max_coverage_garbled_row_raises():
    bad = PDFIMAGES.rsplit("\n", 2)[0] + "\n   1  x  image  NOTANUMBER  2339 ...\n"
    with pytest.raises(ProbeError):
        _parse_max_coverage(bad, page_area=96.0)


def test_has_glyphless_plain_subset_and_case():
    assert _has_glyphless("name type\n---\nGlyphLessFont Type3 ...\n")
    assert _has_glyphless("name type\n---\nABCDEF+glyphlessfont Type3 ...\n")


def test_has_glyphless_real_font_false():
    assert not _has_glyphless(
        "name type\n---\nHelvetica Type1 ...\nABCDEF+Arial TrueType ...\n"
    )


def test_count_mangled_ligatures_counts_intraword_semicolons():
    # macOS Quartz writes a broken ToUnicode map for Calibri/Aptos: the "ti"
    # ligature becomes ";", so pdftotext yields "mee;ng", "informa;on",
    # "no;ce". Real prose never glues a semicolon between two letters.
    text = "The mee;ng notes and the informa;on in this no;ce\fSec;on 2\f"
    assert _count_mangled_ligatures(text) == 4


def test_count_mangled_ligatures_ignores_legitimate_semicolons():
    # Clause separators, list separators and code-ish tokens with a space,
    # digit or symbol on either side are not the tell.
    assert _count_mangled_ligatures("one; two; three\na=1;b=2\nfoo(); bar\f") == 0
    assert _count_mangled_ligatures("") == 0


# The run_probe tests run real coreutils subprocesses (POSIX only).
def test_run_probe_nonzero_exit_raises():
    with pytest.raises(ProbeError):
        run_probe(["false"], timeout=5)


def test_run_probe_missing_binary_raises_and_warns_once():
    # structlog is not routed through stdlib logging here, so use capture_logs.
    from ocr.born_digital import _warned_missing

    _warned_missing.discard(
        "definitely-not-a-real-binary-xyz"
    )  # module-global persists across tests
    with structlog.testing.capture_logs() as logs:
        for _ in range(2):
            with pytest.raises(ProbeError):
                run_probe(["definitely-not-a-real-binary-xyz"], timeout=1)
    warns = [e for e in logs if e.get("event") == "born_digital.poppler_missing"]
    assert len(warns) == 1


def test_run_probe_timeout_kills_a_spinner():
    # sleep emits no output; the deadline must fire in the read loop, not only at wait()
    with pytest.raises(ProbeError):
        run_probe(["sleep", "10"], timeout=0.3)


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS is enforced on Linux")
def test_run_probe_runs_the_child_under_the_memory_cap():
    out = run_probe(["sh", "-c", "ulimit -v"], timeout=5)

    assert int(out) * 1024 == POPPLER_MEMORY_LIMIT


@pytest.mark.parametrize(
    "hard", ["same", "unlimited"], ids=["hard-also-lower", "hard-unlimited"]
)
def test_the_memory_cap_never_raises_a_lower_existing_limit(monkeypatch, hard):
    lower = POPPLER_MEMORY_LIMIT // 2
    hard_limit = lower if hard == "same" else resource.RLIM_INFINITY
    monkeypatch.setattr(resource, "getrlimit", lambda _: (lower, hard_limit))
    launched: list[list[str]] = []
    real_popen = subprocess.Popen

    def spy(cmd, *args, **kwargs):
        launched.append(list(cmd))
        return real_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)

    run_probe(["true"], timeout=5)

    assert launched[0][3] == str(lower // 1024)


def test_run_probe_passes_each_argument_through_the_wrapper_unchanged():
    awkward = ["a b", "$(echo x)", "q'\"", "; exit 3"]

    out = run_probe(["printf", "%s\\n", *awkward], timeout=5)

    assert out.split("\n")[:-1] == awkward


def test_run_probe_output_cap_trips_on_a_flood():
    # The large timeout means only PROBE_MAX_OUTPUT_BYTES can raise in time;
    # `yes` floods stdout, so the cap trips near-instantly.
    with pytest.raises(ProbeError, match="exceeded"):
        run_probe(["yes"], timeout=60)


def _decide(
    page_chars, page_cov, glyphless, min_chars=1, mangled=0
):  # 1 = the shipped default
    with patch(
        "ocr.born_digital._probe_signals",
        return_value=_ProbeSignals(page_chars, page_cov, glyphless, mangled),
    ):
        return classify_original(b"%PDF-1.4 fake", min_chars=min_chars)


def test_born_digital_text_skips():
    d = _decide([1443, 389], {1: 0.0, 2: 0.02}, False)
    assert d.skip is True and d.reason == "born-digital"


def test_image_heavy_born_digital_max_lock_skips():
    # Coverage is pre-computed here by the _probe_signals mock, so this does not
    # exercise _parse_max_coverage (see test_parse_max_coverage_is_max_not_sum).
    # It locks that a page whose largest image is 0.41 (< COVERAGE_THRESHOLD)
    # still skips.
    d = _decide([1443, 1443], {1: 0.0, 2: 0.41}, False)  # largest image 0.41 < COVERAGE
    assert d.skip is True


def test_pure_scan_ocrs():
    assert _decide([0, 0], {1: 1.0, 2: 1.0}, False).skip is False


def test_full_page_searchable_scan_ocrs_via_coverage():
    assert _decide([800], {1: 0.99}, False).skip is False


def test_inset_glyphless_scan_ocrs_via_glyphless():
    assert _decide([800, 800], {1: 0.4, 2: 0.4}, True).skip is False


def test_mangled_text_layer_ocrs_even_when_otherwise_born_digital():
    # An Outlook-for-Mac "print to PDF" passes every presence signal (text on
    # every page, no raster, no glyphless font), but its text layer is garbage
    # ("mee;ng", "le5er", "omce") because Quartz writes a broken ToUnicode for
    # the Calibri/Aptos ligatures. Route it to vision OCR and name the reason
    # and the count.
    d = _decide([1443, 1200, 900], {1: 0.02}, False, mangled=7)
    assert d.skip is False and d.reason == "mangled-text-layer"
    assert d.signals["mangled_hits"] == 7
    # A single hit is enough: over-OCR on doubt is the safe direction.
    assert _decide([1443], {}, False, mangled=1).reason == "mangled-text-layer"
    # ...and the signal is logged on the skip path too, at zero.
    d = _decide([1443], {}, False, mangled=0)
    assert d.skip is True and d.signals["mangled_hits"] == 0
    # The tell is checked LAST: a scan that also carries a stray ";" (an OCR
    # misread in a non-glyphless searchable scan) keeps its scan reason, so
    # the census does not inflate mangled-text-layer with scans.
    d = _decide([0, 0], {1: 1.0, 2: 1.0}, False, mangled=3)
    assert d.skip is False and d.reason == "low-text-page"
    d = _decide([800], {1: 0.99}, False, mangled=3)
    assert d.skip is False and d.reason == "full-page-image"


def test_mixed_textless_last_page_ocrs():
    assert _decide([1443, 0], {1: 0.0, 2: 1.0}, False).skip is False


def test_min_chars_boundary():
    # {1: 0.0} = page 1 carries a raster, so the floor applies; at a raised
    # floor of 50 the boundary sits at 50/49, at the shipped default at 1/0.
    assert _decide([50], {1: 0.0}, False, min_chars=50).skip is True
    assert _decide([49], {1: 0.0}, False, min_chars=50).skip is False
    assert _decide([1], {1: 0.0}, False).skip is True
    assert _decide([0], {1: 0.0}, False).skip is False


def test_coverage_boundary():
    assert _decide([500], {1: 0.84}, False).skip is True
    assert _decide([500], {1: 0.86}, False).skip is False


def test_blank_page_without_raster_is_exempt_from_text_floor():
    # A page with no text AND no raster is a blank verso/divider: nothing for a
    # vision model to read, so it must not send the document to OCR.
    d = _decide([1443, 0], {1: 0.02}, False)
    assert d.skip is True and d.reason == "born-digital"


def test_textless_page_with_inset_raster_still_ocrs():
    # The exemption is for imageless pages only: 0 chars + any raster (even a
    # sub-COVERAGE inset one) is scan-like and keeps the text floor -- and the
    # decision names the offending page, since min_page_chars may come from an
    # exempted blank page.
    d = _decide([1443, 0], {1: 0.02, 2: 0.3}, False)
    assert d.skip is False and d.reason == "low-text-page"
    assert d.signals["low_text_page"] == 2
    # A ppi-0 raster (recorded at coverage 0.0) still counts as "carries a
    # raster": the seam between _parse_max_coverage and the exemption.
    assert _decide([1443, 0], {1: 0.02, 2: 0.0}, False).reason == "low-text-page"


def test_pure_scan_still_ocrs_at_the_shipped_default():
    # A floor of 1 still catches scans: 0 chars plus a full-page raster fails
    # at the shipped default.
    default = make_settings().OCR_BORN_DIGITAL_MIN_CHARS
    d = _decide([0, 0], {1: 1.0, 2: 1.0}, False, min_chars=default)
    assert d.skip is False and d.reason == "low-text-page"


def test_sparse_cover_page_with_logo_skips_at_the_shipped_default():
    # A born-digital booklet whose cover carries 44 chars and a 26% logo raster
    # must pass the floor at the shipped default, not go to vision OCR.
    default = make_settings().OCR_BORN_DIGITAL_MIN_CHARS
    d = _decide([2138, 44, 1633], {2: 0.263}, False, min_chars=default)
    assert d.skip is True and d.reason == "born-digital"
    # With a raster present the floor still applies when it is not met.
    assert _decide([2138, 44], {2: 0.263}, False, min_chars=50).skip is False


def test_probe_failure_fails_safe_to_ocr():
    with patch("ocr.born_digital._probe_signals", side_effect=ProbeError("boom")):
        d = classify_original(b"%PDF junk", min_chars=50)
    assert d.skip is False and d.reason.startswith("probe-failed")


def test_per_probe_failure_including_pdffonts(monkeypatch):
    # Each of the four probes failing in turn must fail safe to OCR.
    for failing in ("pdfinfo", "pdftotext", "pdfimages", "pdffonts"):

        def side_effect(cmd, timeout, _f=failing):
            if cmd[0] == _f:
                raise ProbeError(f"{_f} boom")
            return {
                "pdfinfo": "Pages: 1\nPage size: 595 x 841 pts\n",
                "pdftotext": "hello world enough text here to pass\f",
                "pdfimages": "h1\nh2\n",
            }[cmd[0]]

        monkeypatch.setattr("ocr.born_digital.run_probe", side_effect)
        d = classify_original(b"%PDF", min_chars=5)
        assert d.skip is False


def test_run_probe_read_oserror_raises_probe_error(monkeypatch):
    # An OSError from the read loop (os.read) must surface as ProbeError, not
    # escape raw (the module's fail-safe contract). Spy on Popen to learn the
    # probe's stdout fd, then raise only for reads on THAT fd -- so Popen's own
    # internal errpipe read during construction is untouched and the failure
    # lands in the read loop, not the "could not start" path.
    import ocr.born_digital as bd

    real_read = os.read
    real_popen = bd.subprocess.Popen
    captured: dict[str, int] = {}

    def spy_popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        captured["fd"] = proc.stdout.fileno()
        return proc

    def fake_read(fd, n):
        if fd == captured.get("fd"):
            raise OSError("simulated read failure")
        return real_read(fd, n)

    monkeypatch.setattr(bd.subprocess, "Popen", spy_popen)
    monkeypatch.setattr(bd.os, "read", fake_read)
    # `yes` floods stdout so select() reports readable and the loop reaches read.
    with pytest.raises(ProbeError, match="read failed"):
        run_probe(["yes"], timeout=30)


def test_classify_original_temp_write_oserror_fails_safe(monkeypatch):
    # A temp-file write failure (e.g. ENOSPC) must fail safe to OCR (skip=False),
    # not crash -- the write/probe block is guarded against OSError, narrowly.
    import ocr.born_digital as bd

    class _RaisingWriter:
        def __init__(self, fd):
            os.close(fd)  # release the real fd mkstemp opened; we never use it

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def write(self, _data):
            raise OSError("ENOSPC")

    monkeypatch.setattr(bd.os, "fdopen", lambda fd, *a, **k: _RaisingWriter(fd))
    d = classify_original(b"%PDF fake data", min_chars=50)
    assert d.skip is False
    assert d.reason.startswith("probe-failed")
