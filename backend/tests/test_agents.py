from app.agents import _fake_extract, check_requirement


def test_fake_extract_finds_value():
    [req] = _fake_extract({"clause_ref": "4.2", "text": "Flanges shall be Class 300 RF."})
    assert req.required_value.lower() == "class 300"


def test_no_evidence_is_unresolved():
    j = check_requirement({"text": "x", "required_value": "Class 300"}, [], [])
    assert j.status == "unresolved"


def test_compliant_needs_a_citation():
    evidence = [
        {"id": 9, "text": "Flange rating: Class 300 RF", "filename": "o.pdf", "revision": "0", "page": 2}
    ]
    j = check_requirement({"text": "Flanges shall be Class 300", "required_value": "Class 300"}, evidence, [])
    assert j.status == "compliant"
    assert j.evidence_id == 9
