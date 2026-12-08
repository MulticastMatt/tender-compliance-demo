from app.graph import find_references, revision_key


def test_finds_document_and_standard_references():
    text = (
        "Materials per Specification No. PS-1234-A. Flanges to ASME B16.5 and "
        "testing per API 610. See datasheet DS-22."
    )
    refs = find_references(text)
    assert "PS-1234-A" in refs
    assert "DS-22" in refs
    assert "ASME B16.5" in refs
    assert "API 610" in refs


def test_ignores_words_without_digits():
    assert find_references("as described in this specification and the document below") == []


def test_revision_ordering():
    assert sorted(["C", "A", "B"], key=revision_key) == ["A", "B", "C"]
    assert sorted(["10", "2", "0"], key=revision_key) == ["0", "2", "10"]
    assert revision_key("B") < revision_key("C")
