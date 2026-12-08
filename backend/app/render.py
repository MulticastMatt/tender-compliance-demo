"""Render a source page with the cited region highlighted, so a reviewer can verify a
verdict against the original document at a glance."""

from __future__ import annotations

import io
import os
import tempfile
from contextlib import contextmanager

import pdfplumber

from .config import settings
from .parsing import PDFIUM_LOCK

HIGHLIGHT_FILL = (227, 255, 48, 110)  # lime accent
HIGHLIGHT_STROKE = (100, 55, 221)  # purple
PAD = 4  # points of breathing room around the box


@contextmanager
def local_copy(storage_key: str):
    """Yield a local path for a stored original (downloads from S3 when needed)."""
    if not storage_key.startswith("s3://"):
        yield storage_key
        return
    import boto3

    bucket, key = storage_key[5:].split("/", 1)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        path = tmp.name
    try:
        boto3.client("s3", region_name=settings.aws_region).download_file(bucket, key, path)
        yield path
    finally:
        os.unlink(path)


def render_highlight(pdf_path: str, page_number: int, bbox: dict[str, float], resolution: int = 110) -> bytes:
    """PNG of one page with `bbox` (PDF points, top-left origin) outlined and shaded."""
    with PDFIUM_LOCK:
        with pdfplumber.open(pdf_path) as pdf:
            page = pdf.pages[page_number - 1]
            box = (
                max(bbox["x0"] - PAD, 0),
                max(bbox["top"] - PAD, 0),
                min(bbox["x1"] + PAD, float(page.width)),
                min(bbox["bottom"] + PAD, float(page.height)),
            )
            image = page.to_image(resolution=resolution)
            image.draw_rect(box, fill=HIGHLIGHT_FILL, stroke=HIGHLIGHT_STROKE, stroke_width=3)
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue()
