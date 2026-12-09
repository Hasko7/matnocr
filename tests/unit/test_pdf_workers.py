import pytest

from matnocr import pdf_workers
from matnocr.config import PdfJobs


@pytest.mark.parametrize(
    ("cpu_count", "pages", "jobs", "expected"),
    [
        (8, 23, PdfJobs.AUTO, 1),
        (8, 24, PdfJobs.AUTO, 2),
        (1, 89, PdfJobs.AUTO, 1),
        (8, 89, PdfJobs.ONE, 1),
        (8, 89, PdfJobs.FOUR, 4),
        (8, 3, PdfJobs.FOUR, 3),
    ],
)
def test_pdf_worker_policy(
    cpu_count: int,
    pages: int,
    jobs: PdfJobs,
    expected: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pdf_workers.os, "cpu_count", lambda: cpu_count)
    assert pdf_workers.resolve_workers(jobs, pages) == expected
