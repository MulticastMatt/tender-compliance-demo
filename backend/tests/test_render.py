import io
import os

import pytest
from PIL import Image

from app.render import HIGHLIGHT_STROKE, render_highlight

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "..", "evals", "samples", "OF-7_rev0.pdf")


@pytest.mark.skipif(not os.path.exists(SAMPLE), reason="sample PDFs not generated")
def test_highlight_is_drawn_where_the_box_is():
    bbox = {"x0": 72.0, "top": 100.0, "x1": 300.0, "bottom": 130.0}
    png = render_highlight(SAMPLE, 1, bbox, resolution=72)  # 72 dpi: 1 point = 1 pixel
    img = Image.open(io.BytesIO(png)).convert("RGB")
    # Pixel on the box's left edge carries the stroke colour; one far away does not.
    edge = img.getpixel((72 - 4, 115))
    far = img.getpixel((500, 700))
    assert abs(edge[0] - HIGHLIGHT_STROKE[0]) < 30 and abs(edge[1] - HIGHLIGHT_STROKE[1]) < 40
    assert far == (255, 255, 255)
