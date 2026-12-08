"""Units and numeric bounds, computed in code so the model never does arithmetic.

The checker prompt forbids unit conversion, because a model that converts 250 psig to bar in
its head will sometimes get it wrong, and nobody can audit that. Instead this module finds the
quantities in a requirement and in each evidence passage, converts evidence quantities into the
requirement's unit, and checks the bound ("at least", "shall not exceed"). The results go to
the model as stated facts. The model still decides which quantity answers the requirement
(design pressure, not hydrotest pressure); code only does the maths.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# unit spelling -> (dimension, factor to base unit, offset, pressure reference)
# Base units: bar, m3/h, kW, mm, degC, day, V, Hz, rpm.
_UNITS: dict[str, tuple[str, float, float, str | None]] = {
    "bar g": ("pressure", 1.0, 0.0, "g"),
    "bar(g)": ("pressure", 1.0, 0.0, "g"),
    "barg": ("pressure", 1.0, 0.0, "g"),
    "bar a": ("pressure", 1.0, 0.0, "a"),
    "bar(a)": ("pressure", 1.0, 0.0, "a"),
    "bara": ("pressure", 1.0, 0.0, "a"),
    "bar": ("pressure", 1.0, 0.0, None),
    "psig": ("pressure", 0.0689476, 0.0, "g"),
    "psia": ("pressure", 0.0689476, 0.0, "a"),
    "psi": ("pressure", 0.0689476, 0.0, None),
    "kpa": ("pressure", 0.01, 0.0, None),
    "mpa": ("pressure", 10.0, 0.0, None),
    "kg/cm2": ("pressure", 0.980665, 0.0, None),
    "m3/h": ("flow", 1.0, 0.0, None),
    "m³/h": ("flow", 1.0, 0.0, None),
    "l/s": ("flow", 3.6, 0.0, None),
    "gpm": ("flow", 0.227125, 0.0, None),
    "kw": ("power", 1.0, 0.0, None),
    "hp": ("power", 0.745700, 0.0, None),
    "mm": ("length", 1.0, 0.0, None),
    "m": ("length", 1000.0, 0.0, None),
    "ft": ("length", 304.8, 0.0, None),
    "inch": ("length", 25.4, 0.0, None),
    "inches": ("length", 25.4, 0.0, None),
    "°c": ("temperature", 1.0, 0.0, None),
    "degc": ("temperature", 1.0, 0.0, None),
    "°f": ("temperature", 5 / 9, -32 * 5 / 9, None),
    "degf": ("temperature", 5 / 9, -32 * 5 / 9, None),
    "weeks": ("time", 7.0, 0.0, None),
    "week": ("time", 7.0, 0.0, None),
    "days": ("time", 1.0, 0.0, None),
    "day": ("time", 1.0, 0.0, None),
    "v": ("voltage", 1.0, 0.0, None),
    "kv": ("voltage", 1000.0, 0.0, None),
    "hz": ("frequency", 1.0, 0.0, None),
    "rpm": ("speed", 1.0, 0.0, None),
}

_UNIT_ALT = "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True))
_QTY_RE = re.compile(rf"(\d+(?:[.,]\d+)?)\s*({_UNIT_ALT})(?![A-Za-z0-9])", re.IGNORECASE)

_GE = re.compile(r"\b(at least|minimum|min\.|not less than|no less than)\s*(of\s*)?$|≥\s*$", re.I)
_LE = re.compile(
    r"\b(not exceed|not to exceed|maximum|max\.|not more than|no more than|within|up to)\s*(of\s*)?$"
    r"|≤\s*$",
    re.I,
)


@dataclass(frozen=True)
class Quantity:
    text: str  # as written
    value: float
    unit: str  # as written, lower-cased
    dimension: str
    ref: str | None  # pressure gauge/absolute
    bound: str  # "ge", "le" or "eq" (requirements only)

    def to_base(self) -> float:
        _, factor, offset, _ = _UNITS[self.unit]
        return self.value * factor + offset


def _number(s: str) -> float:
    if "," in s:
        whole, frac = s.split(",", 1)
        s = whole + frac if len(frac) == 3 else f"{whole}.{frac}"
    return float(s)


def quantities(text: str) -> list[Quantity]:
    out = []
    for m in _QTY_RE.finditer(text):
        unit = re.sub(r"\s+", " ", m.group(2).lower())
        dim, _, _, ref = _UNITS[unit]
        before = text[max(0, m.start() - 40) : m.start()]
        bound = "ge" if _GE.search(before) else "le" if _LE.search(before) else "eq"
        out.append(Quantity(m.group(0), _number(m.group(1)), unit, dim, ref, bound))
    return out


def _from_base(base: float, unit: str) -> float:
    _, factor, offset, _ = _UNITS[unit]
    return (base - offset) / factor


def _fmt(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def compare(required: Quantity, offered: Quantity) -> str | None:
    """One sentence of fact, or None if the two quantities are not comparable."""
    if required.dimension != offered.dimension:
        return None
    if required.ref and offered.ref and required.ref != offered.ref:
        return f"{offered.text} is {'absolute' if offered.ref == 'a' else 'gauge'} pressure; not compared."
    converted = _from_base(offered.to_base(), required.unit)
    same_unit = _UNITS[required.unit][1:3] == _UNITS[offered.unit][1:3]
    shown = offered.text if same_unit else f"{offered.text} = {_fmt(converted)} {required.unit}"
    target = required.to_base()
    got = offered.to_base()
    tol = 1e-6 * max(abs(target), 1.0)
    if required.bound == "ge":
        ok, rule = got >= target - tol, f"at least {required.text}"
    elif required.bound == "le":
        ok, rule = got <= target + tol, f"at most {required.text}"
    else:
        ok, rule = abs(got - target) <= max(tol, 0.005 * abs(target)), f"equal to {required.text}"
    return f"{shown}; {'meets' if ok else 'does NOT meet'} {rule}."


def unit_facts(requirement_text: str, evidence: list[dict]) -> list[tuple[int, str]]:
    """(evidence id, fact) for every comparable pair of requirement and evidence quantities."""
    reqs = quantities(requirement_text)
    facts = []
    for e in evidence:
        for offered in quantities(e["text"]):
            for required in reqs:
                fact = compare(required, offered)
                if fact:
                    facts.append((e["id"], fact))
    return facts
