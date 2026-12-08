"""Generate small, synthetic tender packages for demos and evals.

Run:  python evals/make_sample_docs.py  (writes PDFs to evals/samples/)

Both packages are invented for testing.

"sample" (PS-100 + OF-7) is the smoke test:
- PS-100 has two revisions. Rev B changes the flange class, so a correct system must read rev B.
- Clause 2.5 cites datasheet DS-22, which is not in the package (a "ghost spec").
- The offer states a deviation on the motor rating.

"hard" (PS-200 + OF-12) is built from failure modes seen in real bid evaluation:
- units differ between spec and offer (bar g vs psig), with a distractor pressure nearby
- the offer body says "per specification" but a deviation table on page 2 contradicts it
- a requirement tightens between spec revisions (delivery 20 -> 16 weeks)
- a negative requirement ("shall not be used")
- a requirement the offer is silent on
- the offer itself is revised, and only revision 1 meets the coating clause
- a multi-value requirement where one value fails (voltage/frequency)
- a near-miss identifier (seal Plan 53A required, 53B offered)

"bid" adds a second vendor's offer (OF-15) to the hard package, for the bid comparison.
"""

import os

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

OUT = os.path.join(os.path.dirname(__file__), "samples")

SPEC_COMMON = [
    "1. General",
    "1.1 This specification covers horizontal centrifugal pumps for cooling water service.",
    "2. Design",
    "2.1 Pumps shall comply with API 610.",
    None,  # 2.2 differs by revision
    "2.3 Rated flow shall be 250 m3/h at 45 m head.",
    "2.4 The driver shall be an electric motor rated 75 kW, 4 pole, IP55.",
    "2.5 Mechanical seals shall be supplied per datasheet DS-22.",
    "3. Testing",
    "3.1 A witnessed performance test shall be carried out at the vendor's works.",
]

OFFER = [
    "Commercial and technical offer OF-7 for cooling water pumps",
    "1. Pump design: horizontal centrifugal, built to API 610.",
    "2. Flange rating: ASME B16.5 Class 300 RF on suction and discharge.",
    "3. Duty point: 250 m3/h at 45 m head.",
    "4. Motor: 55 kW, 4 pole, IP55. Deviation: a 55 kW motor is offered as an alternative.",
    "5. Testing: witnessed performance test at our works is included in the price.",
    "6. Seals: single cartridge mechanical seal, vendor standard.",
]


def write(path: str, title: str, lines: list[str]) -> None:
    c = canvas.Canvas(path, pagesize=A4, invariant=1)  # byte-identical on every run
    _, height = A4
    y = height - 72
    c.setFont("Helvetica-Bold", 13)
    c.drawString(72, y, title)
    y -= 36
    c.setFont("Helvetica", 10.5)
    for line in lines:
        if line[0].isdigit() and line.split(" ", 1)[0].count(".") == 1 and line[1] == ".":
            y -= 10  # extra space before section headings
        c.drawString(72, y, line)
        y -= 16
    c.save()


# ---- hard package -------------------------------------------------------------------------

HARD_SPEC_P1 = [
    "1. General",
    "1.1 This specification covers centrifugal pumps for hydrocarbon transfer service.",
    "2. Design",
    "2.1 Design pressure shall be at least 16 bar g.",
    "2.2 Pump casing material shall be ASTM A351 CF3M (316L stainless steel).",
    "2.3 Asbestos-containing gaskets shall not be used.",
    "2.4 Mechanical seals shall comply with API 682 and use flush Plan 53A.",
    "2.5 Motors shall be efficiency class IE3, enclosure IP55, for 400 V 50 Hz supply.",
    "2.6 Surface preparation and coating shall meet ISO 12944 corrosivity category C4.",
]


def hard_spec_p2(rev: str) -> list:
    delivery = (
        "3.1 Delivery shall be within 20 weeks of purchase order."
        if rev == "A"
        else "3.1 Delivery shall not exceed 16 weeks from purchase order."
    )
    return [
        "3. Commercial",
        delivery,
        "3.2 Recommended spare parts for two years of operation shall be quoted as a separate price.",
    ]


def hard_offer(rev: str) -> list[list]:
    painting = (
        "6. Painting: vendor standard paint system."
        if rev == "0"
        else "6. Painting: ISO 12944 C4, high durability, three-coat epoxy and polyurethane system."
    )
    p1 = []
    if rev == "1":
        p1.append("Revision 1 supersedes revision 0. Change: painting system updated.")
    p1 += [
        "1. Design pressure: 250 psig. Hydrostatic test pressure: 375 psig.",
        "2. Materials: per specification.",
        "3. Gaskets: non-asbestos spiral wound, 316L windings with graphite filler.",
        "4. Mechanical seal: API 682 Category 2 cartridge seal with Plan 53B flush system.",
        "5. Motor: IE3, IP55, 460 V 60 Hz, TEFC.",
        painting,
    ]
    p2 = [
        "7. Commercial",
        "7.1 Delivery: 18 weeks ex works from receipt of purchase order.",
        "7.2 Offer validity: 90 days.",
        "8. Deviations and exceptions",
        (
            "table",
            [
                ("Clause", "Item", "Specified", "Offered"),
                ("2.2", "Casing material", "ASTM A351 CF3M", "ASTM A890 Gr 4A (Duplex 2205)"),
                ("2.5", "Motor supply", "400 V 50 Hz", "460 V 60 Hz"),
            ],
            (50, 110, 120, 170),
        ),
    ]
    return [p1, p2]


# A second vendor for the bid comparison. Stronger on most clauses, but its coating is one
# corrosivity category short (C3 against C4), and it answers the spare parts clause.
SECOND_OFFER = [
    [
        "1. Design data: design pressure 20 bar g; maximum allowable working pressure 20 bar g.",
        "2. Casing material: ASTM A351 CF3M.",
        "3. Gaskets: non-asbestos spiral wound, 316L with graphite.",
        "4. Mechanical seal: API 682 Category 2 cartridge seal, flush Plan 53A.",
        "5. Motor: IE3, IP55, 400 V 50 Hz, TEFC.",
        "6. Painting: ISO 12944 corrosivity category C3, medium durability.",
    ],
    [
        "7. Commercial",
        "7.1 Delivery: 14 weeks from purchase order, ex works.",
        "7.2 Spare parts: recommended spares for two years of operation are quoted separately "
        "in price schedule B.",
        "7.3 Offer validity: 60 days.",
    ],
]


def write_pages(path: str, title: str, pages: list[list]) -> None:
    """Multi-page writer. A page item is a line of text (wrapped) or ("table", rows, col_widths)."""
    c = canvas.Canvas(path, pagesize=A4, invariant=1)  # byte-identical on every run
    _, height = A4
    left, width = 72, A4[0] - 144
    for n, items in enumerate(pages, start=1):
        y = height - 72
        c.setFont("Helvetica-Bold", 13)
        c.drawString(left, y, title if n == 1 else f"{title} (page {n})")
        y -= 36
        for item in items:
            if isinstance(item, tuple):
                _, rows, cols = item
                row_h = 20
                y -= 12
                c.setLineWidth(0.6)
                for i, row in enumerate(rows):
                    c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", 9.5)
                    x = left
                    for cell, w in zip(row, cols, strict=True):
                        c.rect(x, y - 6, w, row_h, stroke=1, fill=0)
                        c.drawString(x + 4, y, cell)
                        x += w
                    y -= row_h
                y -= 10
                continue
            c.setFont("Helvetica", 10.5)
            head = item.split(" ", 1)[0]
            if head.endswith(".") and head[:-1].isdigit():
                y -= 10  # extra space before section headings
            words, line = item.split(), ""
            indent = 0
            for word in words:
                trial = f"{line} {word}".strip()
                if stringWidth(trial, "Helvetica", 10.5) > width - indent:
                    c.drawString(left + indent, y, line)
                    y -= 16
                    line, indent = word, 18
                else:
                    line = trial
            c.drawString(left + indent, y, line)
            y -= 16
        c.showPage()
    c.save()


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    for rev, flange in (("A", "Class 150 RF"), ("B", "Class 300 RF")):
        lines = [
            ln if ln else f"2.2 Flanges shall be ASME B16.5 {flange}." for ln in SPEC_COMMON
        ]
        write(os.path.join(OUT, f"PS-100_rev{rev}.pdf"), f"Pump specification PS-100, revision {rev}", lines)
    write(os.path.join(OUT, "OF-7_rev0.pdf"), "Offer OF-7, revision 0", OFFER)
    for rev in ("A", "B"):
        write_pages(
            os.path.join(OUT, f"PS-200_rev{rev}.pdf"),
            f"Process pump specification PS-200, revision {rev}",
            [HARD_SPEC_P1, hard_spec_p2(rev)],
        )
    for rev in ("0", "1"):
        write_pages(os.path.join(OUT, f"OF-12_rev{rev}.pdf"), f"Offer OF-12, revision {rev}", hard_offer(rev))
    write_pages(os.path.join(OUT, "OF-15_rev0.pdf"), "Offer OF-15, revision 0", SECOND_OFFER)
    print(f"Wrote sample PDFs to {OUT}")


if __name__ == "__main__":
    main()
