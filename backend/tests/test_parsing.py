from app.parsing import clause_of, group_lines


def line(text, top, x0=50.0, height=10.0):
    return {"text": text, "x0": x0, "top": top, "x1": x0 + 400, "bottom": top + height}


def test_clause_detection():
    assert clause_of("4.2.1 The pump shall") == "4.2.1"
    assert clause_of("5. General") == "5"
    assert clause_of("Pump P-101 shall") is None
    assert clause_of("2026 edition") is None


def test_new_block_per_clause_and_bbox_merge():
    blocks = group_lines(
        3,
        [
            line("4.1 The pump shall be centrifugal", 100),
            line("and horizontally split.", 112),
            line("4.2 Flanges shall be ASME B16.5 Class 300", 124),
        ],
    )
    assert [b.clause_ref for b in blocks] == ["4.1", "4.2"]
    assert blocks[0].text == "4.1 The pump shall be centrifugal and horizontally split."
    assert blocks[0].bbox["top"] == 100 and blocks[0].bbox["bottom"] == 122
    assert all(b.page == 3 for b in blocks)


def test_large_gap_starts_new_block():
    blocks = group_lines(1, [line("Notes", 100), line("Something else", 160)])
    assert len(blocks) == 2
