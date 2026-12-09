"""Run searchable PDF OCR in a bounded number of independent Windows processes."""

import asyncio
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from time import perf_counter

from .config import PdfJobs
from .engine import OcrRunResult, PageCallback, RunStartCallback, recognize_pdf

AUTO_MIN_PAGES = 24


def resolve_workers(jobs: PdfJobs, page_count: int) -> int:
    """Keep short automatic runs in-process and cap workers by selected pages."""
    if jobs == PdfJobs.AUTO:
        return 2 if page_count >= AUTO_MIN_PAGES and (os.cpu_count() or 1) > 1 else 1
    return min(int(jobs), max(page_count, 1))


def _recognize_chunk(
    source: Path, language: str, dpi: int, selection: str, preserve_layout: bool
) -> OcrRunResult:
    # One document and one Windows OCR engine are reused for this chunk.
    return asyncio.run(
        recognize_pdf(
            source,
            language,
            dpi,
            page_selection=selection,
            preserve_layout=preserve_layout,
            pdf_text_layer=True,
        )
    )


def recognize_in_workers(
    source: Path,
    language: str,
    dpi: int,
    indices: list[int],
    workers: int,
    *,
    preserve_layout: bool,
    on_start: RunStartCallback | None,
    on_page: PageCallback | None,
) -> OcrRunResult:
    """Transfer OCR page results only, then restore order for the PDF writer."""
    start = perf_counter()
    if on_start is not None:
        on_start(len(indices))
    results: list[OcrRunResult] = []
    with ProcessPoolExecutor(
        max_workers=workers, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        futures = []
        for worker in range(workers):
            first = worker * len(indices) // workers
            last = (worker + 1) * len(indices) // workers
            selection = ",".join(str(index + 1) for index in indices[first:last])
            futures.append(
                pool.submit(
                    _recognize_chunk, source, language, dpi, selection, preserve_layout
                )
            )
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            if on_page is not None:
                for page in result.pages:
                    on_page(page)

    pages = sorted(
        (page for result in results for page in result.pages),
        key=lambda page: page.page_number,
    )
    return OcrRunResult(
        pdf_path=source,
        language_tag=language,
        dpi=dpi,
        pages=tuple(pages),
        total_seconds=perf_counter() - start,
        total_bitmap_seconds=sum(result.total_bitmap_seconds for result in results),
        total_ocr_seconds=sum(result.total_ocr_seconds for result in results),
        original_pages=sum(result.original_pages for result in results),
        rendered_pages=sum(result.rendered_pages for result in results),
        non_text_validation_pages=sum(
            result.non_text_validation_pages for result in results
        ),
        skipped_non_text_pages=sum(result.skipped_non_text_pages for result in results),
    )
