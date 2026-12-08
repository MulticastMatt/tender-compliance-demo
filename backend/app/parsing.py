"""Stage 1 and 2 of ingestion: read pages, rebuild lines from coordinates, group lines into
structural blocks (one clause each where clause numbers are present).

Every block keeps its page number and bounding box. That is what makes citations possible.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterable

import pdfplumber

from .config import settings
from .models import Block

# pdfplumber renders pages with pdfium, which is not thread-safe: two pages drawn at once (the
# spec and offer images load together) crash the process with a malloc error. FastAPI runs sync
# endpoints on a thread pool, so every page render takes this lock.
PDFIUM_LOCK = threading.Lock()

CLAUSE_RE = re.compile(r"^\s*((?:\d+\.)+\d+|\d+\.)\s+\S")


def clause_of(line: str) -> str | None:
    m = CLAUSE_RE.match(line)
    return m.group(1).rstrip(".") if m else None


def _merge_bbox(a: dict[str, float] | None, b: dict[str, float]) -> dict[str, float]:
    if a is None:
        return dict(b)
    return {
        "x0": min(a["x0"], b["x0"]),
        "top": min(a["top"], b["top"]),
        "x1": max(a["x1"], b["x1"]),
        "bottom": max(a["bottom"], b["bottom"]),
    }


def group_lines(page_number: int, lines: Iterable[dict]) -> list[Block]:
    """Group text lines into blocks.

    A new block starts when a line begins with a clause number (e.g. "4.2.1 ") or when the
    vertical gap to the previous line is larger than 1.5 line heights.
    `lines` are dicts with text, x0, top, x1, bottom (pdfplumber's extract_text_lines shape).
    """
    blocks: list[Block] = []
    cur_text: list[str] = []
    cur_box: dict[str, float] | None = None
    cur_clause: str | None = None
    prev_bottom: float | None = None

    def flush():
        nonlocal cur_text, cur_box, cur_clause
        if cur_text and cur_box is not None:
            blocks.append(
                Block(page=page_number, bbox=cur_box, text=" ".join(cur_text).strip(), clause_ref=cur_clause)
            )
        cur_text, cur_box, cur_clause = [], None, None

    for ln in sorted(lines, key=lambda d: (round(d["top"]), d["x0"])):
        text = ln["text"].strip()
        if not text:
            continue
        height = max(ln["bottom"] - ln["top"], 1.0)
        box = {k: float(ln[k]) for k in ("x0", "top", "x1", "bottom")}
        starts_clause = clause_of(text)
        big_gap = prev_bottom is not None and (ln["top"] - prev_bottom) > 1.5 * height
        if starts_clause or big_gap:
            flush()
            cur_clause = starts_clause
        cur_text.append(text)
        cur_box = _merge_bbox(cur_box, box)
        prev_bottom = ln["bottom"]
    flush()
    return blocks


def parse_pdf(path: str) -> tuple[list[Block], int]:
    """Parse a born-digital PDF with pdfplumber. Returns blocks and page count."""
    blocks: list[Block] = []
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            lines = page.extract_text_lines(layout=False, strip=True)
            page_blocks = group_lines(i, lines)
            if not page_blocks and settings.use_textract:
                # Likely a scanned page: no text layer. Route it to OCR.
                with PDFIUM_LOCK:
                    img = page.to_image(resolution=200).original
                page_blocks = _textract_image(i, img, page.width, page.height)
            blocks.extend(page_blocks)
        return blocks, len(pdf.pages)


def _textract_image(page_number: int, pil_image, width: float, height: float) -> list[Block]:
    """OCR one page image with Amazon Textract and convert LINE results to blocks."""
    import io

    import boto3

    buf = io.BytesIO()
    pil_image.save(buf, format="PNG")
    client = boto3.client("textract", region_name=settings.aws_region)
    resp = client.detect_document_text(Document={"Bytes": buf.getvalue()})
    lines = []
    for b in resp.get("Blocks", []):
        if b["BlockType"] != "LINE":
            continue
        bb = b["Geometry"]["BoundingBox"]  # ratios of page size
        lines.append(
            {
                "text": b["Text"],
                "x0": bb["Left"] * width,
                "top": bb["Top"] * height,
                "x1": (bb["Left"] + bb["Width"]) * width,
                "bottom": (bb["Top"] + bb["Height"]) * height,
            }
        )
    return group_lines(page_number, lines)
