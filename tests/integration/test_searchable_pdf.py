"""Exercise the searchable PDF CLI with real Windows OCR and PDFIUM search."""

from contextlib import closing
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from typer.testing import CliRunner

from matnocr.cli import app

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("ocr_language", ["de", "ar"], indirect=True)
def test_searchable_scan_preserves_pixels_and_embeds_words(
    ocr_language: str, synthetic_scanned_pdf: Path, tmp_path: Path
) -> None:
    destination = tmp_path / "searchable.pdf"
    result = CliRunner().invoke(
        app,
        [
            str(synthetic_scanned_pdf),
            "--lang",
            ocr_language,
            "-o",
            str(destination),
            "--quiet",
        ],
    )
    assert result.exit_code == 0, result.output or repr(result.exception)
    word = "كتاب" if ocr_language.startswith("ar") else "Schüler"
    with (
        pdfium.PdfDocument(synthetic_scanned_pdf) as source,
        pdfium.PdfDocument(destination) as output,
    ):
        assert len(source) == len(output) == 1
        with closing(source[0]) as original, closing(output[0]) as updated:
            with (
                closing(original.render()) as before,
                closing(updated.render()) as after,
            ):
                assert (before.width, before.height, bytes(before.buffer)) == (
                    after.width,
                    after.height,
                    bytes(after.buffer),
                )
            with (
                closing(updated.get_textpage()) as text,
                closing(text.search(word)) as found,
            ):
                assert found.get_next() is not None


def test_searchable_pdf_keeps_existing_text_and_protects_input(
    english_ocr_language: str,
    synthetic_pdf: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = synthetic_pdf.read_bytes()
    runner = CliRunner()
    args = [str(synthetic_pdf), "--lang", english_ocr_language, "--quiet"]
    rejected = runner.invoke(app, [*args, "--force", "-o", str(synthetic_pdf)])
    assert rejected.exit_code == 1
    assert "different filename" in rejected.stderr
    assert synthetic_pdf.read_bytes() == before

    from matnocr.config import OutputFormat
    from matnocr.output import make_output_path

    monkeypatch.setenv("MATNOCR_CONFIG_HOME", str(tmp_path / "settings"))
    destination = make_output_path(
        synthetic_pdf, english_ocr_language, 300, OutputFormat.PDF
    )
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output or repr(result.exception)
    with pdfium.PdfDocument(destination) as output, closing(output[0]) as page:
        with closing(page.get_textpage()) as text:
            assert text.get_text_bounded().strip() == "MATNOCR TEST 123"
