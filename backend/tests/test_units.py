from app.units import compare, quantities, unit_facts


def _q(text):
    (q,) = quantities(text)
    return q


def test_psig_against_bar_g_lower_bound():
    req = _q("Design pressure shall be at least 16 bar g.")
    assert req.bound == "ge" and req.ref == "g"
    fact = compare(req, _q("Design pressure: 250 psig."))
    assert "17.24 bar g" in fact and "meets at least 16 bar g" in fact
    assert "does NOT meet" in compare(req, _q("Design pressure: 220 psig."))


def test_upper_bound_same_unit():
    req = _q("Delivery shall not exceed 16 weeks from purchase order.")
    assert req.bound == "le"
    assert compare(req, _q("Delivery: 18 weeks ex works")) == "18 weeks; does NOT meet at most 16 weeks."
    assert "meets" in compare(req, _q("Delivery: 100 days"))  # 14.29 weeks


def test_gauge_and_absolute_are_not_mixed():
    assert "not compared" in compare(_q("at least 16 barg"), _q("250 psia"))


def test_equality_and_mismatch():
    facts = [f for _, f in unit_facts("for 400 V 50 Hz supply", [{"id": 1, "text": "460 V 60 Hz"}])]
    assert facts == ["460 V; does NOT meet equal to 400 V.", "60 Hz; does NOT meet equal to 50 Hz."]


def test_identifiers_are_not_quantities():
    assert quantities("API 682 Plan 53A, ASME B16.5 Class 300, ISO 12944 C4, IE3, 316L") == []


def test_temperature_offset_and_flow():
    assert "= 121.11 °c" in compare(_q("maximum 150 °C"), _q("250 °F"))
    assert "= 249.84 m3/h" in compare(_q("250 m3/h"), _q("1100 gpm"))
