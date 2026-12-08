"""Embed OCR text in the original PDF's page content streams."""

import os
from io import BytesIO
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

import pikepdf
from bidi import get_display
from fpdf import FPDF
from fpdf.enums import TextMode

from .engine import OcrPageResult, OcrRunResult
from .languages import is_rtl
from .output import validate_output_path
from .pages import resolve_page_indices


def validate_searchable_pdf(
    source: Path, destination: Path, selection: str | None
) -> None:
    """Reject unsupported page geometry and input replacement before OCR."""
    if destination == source or (destination.exists() and destination.samefile(source)):
        raise ValueError("Choose a different filename for the searchable PDF.")
    font = windows_font()
    if not font.is_file():
        raise FileNotFoundError(
            f"Searchable PDF requires the Windows Arial font: {font}"
        )
    try:
        with pikepdf.open(source) as document:
            for index in resolve_page_indices(selection, len(document.pages)):
                page = document.pages[index]
                box = list(page.mediabox)
                if (
                    page.rotation % 360
                    or list(page.cropbox) != box
                    or box[:2] != [0, 0]
                    or page.obj.get("/UserUnit", 1) != 1
                ):
                    raise ValueError(
                        f"Page {index + 1}: searchable PDF export currently requires "
                        "an unrotated, uncropped page with a standard origin and scale."
                    )
    except pikepdf.PdfError as error:
        raise ValueError(f"Could not open the input PDF: {error}") from error


def windows_font() -> Path:
    return Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"


def make_text_layer(
    page: OcrPageResult, width: float, height: float, font: Path, *, rtl: bool
) -> BytesIO:
    layer = FPDF(unit="pt", format=(width, height))
    layer.add_page()
    layer.add_font("OCR", fname=font)
    layer.text_mode = TextMode.INVISIBLE
    scale_x, scale_y = width / page.width, height / page.height
    for line in page.word_lines:
        if not line:
            continue
        words = sorted(line, key=lambda word: word.x, reverse=rtl)
        font_size = median(word.height for word in words) * scale_y
        baseline = median(word.y + 0.9 * word.height for word in words) * scale_y
        layer.set_font("OCR", size=font_size)
        for word in words:
            # Visual order with one Unicode mapping per character avoids RTL ligatures.
            text = get_display(word.text)
            assert isinstance(text, str)
            layer.set_stretching(100)
            natural_width = layer.get_string_width(text)
            if natural_width <= 0:
                continue
            stretch = word.width * scale_x / natural_width
            x = word.x * scale_x
            if rtl:
                x -= layer.get_string_width(" ") * stretch
                text = " " + text
            else:
                text += " "
            layer.set_stretching(100 * stretch)
            layer.text(x, baseline, text)
    return BytesIO(layer.output())


def embed_text(document: pikepdf.Pdf, page: pikepdf.Page, layer: pikepdf.Pdf) -> None:
    layer_page = layer.pages[0]
    layer_fonts = layer_page.Resources.get("/Font")
    if not layer_fonts:
        return

    # Copy resource dictionaries so other pages keep their inherited resources.
    resources = pikepdf.Dictionary(dict(page.Resources.items()))
    original_fonts = resources.get("/Font")
    fonts = pikepdf.Dictionary(dict(original_fonts.items()) if original_fonts else {})
    names = {}
    for key, font in layer_fonts.items():
        name = pikepdf.Name.random(prefix="MatnOCR-")
        fonts[name] = document.copy_foreign(font)
        names[key] = name
    resources.Font = fonts
    page.obj.Resources = resources

    # Use one invisible text object with absolute word matrices and explicit spaces.
    instruction = pikepdf.ContentStreamInstruction
    operator = pikepdf.Operator
    contents = [instruction([], operator("BT")), instruction([3], operator("Tr"))]
    horizontal_scale = 1
    for item in pikepdf.parse_content_stream(layer_page):
        match str(item.operator):
            case "Tf":
                name, size = item.operands
                contents.append(instruction([names[str(name)], size], item.operator))
            case "Tz":
                horizontal_scale = item.operands[0] / 100
            case "Td":
                x, y = item.operands
                contents.append(
                    instruction([horizontal_scale, 0, 0, 1, x, y], operator("Tm"))
                )
            case "Tj":
                contents.append(item)
    contents.append(instruction([], operator("ET")))
    encoded = b"q\n" + pikepdf.unparse_content_stream(contents) + b"\nQ\n"
    page.contents_add(document.make_stream(encoded), prepend=True)


def write_searchable_pdf(
    result: OcrRunResult, destination: Path, *, force: bool
) -> Path:
    """Write the PDF copy only after the complete document has been saved."""
    validate_output_path(destination, force=force)
    if destination == result.pdf_path or (
        destination.exists() and destination.samefile(result.pdf_path)
    ):
        raise ValueError("Choose a different filename for the searchable PDF.")
    temporary_path = None
    try:
        with pikepdf.open(result.pdf_path) as document:
            if "/Lang" not in document.Root:
                document.Root.Lang = result.language_tag
            rtl = is_rtl(result.language_tag)
            font = windows_font()
            for recognized_page in result.pages:
                if not any(recognized_page.word_lines):
                    continue
                page = document.pages[recognized_page.page_number - 1]
                _, _, width, height = page.mediabox
                data = make_text_layer(
                    recognized_page, float(width), float(height), font, rtl=rtl
                )
                with pikepdf.open(data) as layer:
                    embed_text(document, page, layer)
            with NamedTemporaryFile(
                dir=destination.parent, suffix=".tmp", delete=False
            ) as stream:
                temporary_path = Path(stream.name)
            document.save(temporary_path)
        if force:
            temporary_path.replace(destination)
        else:
            # MatnOCR runs on Windows, where rename refuses an existing target.
            temporary_path.rename(destination)
    except pikepdf.PdfError as error:
        raise ValueError(f"Could not write the searchable PDF: {error}") from error
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return destination
