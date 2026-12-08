"""Generate a small, synthetic tender package for demos and evals.

Run:  python evals/make_sample_docs.py  (writes PDFs to evals/samples/)

The package is invented for testing. It is deliberately small but exercises the hard cases:
- PS-100 has two revisions. Rev B changes the flange class, so a correct system must read rev B.
- Clause 2.5 cites datasheet DS-22, which is not in the package (a "ghost spec").
- The offer states a deviation on the motor rating.
"""

import os

from reportlab.lib.pagesizes import A4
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
    c = canvas.Canvas(path, pagesize=A4)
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


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    for rev, flange in (("A", "Class 150 RF"), ("B", "Class 300 RF")):
        lines = [
            ln if ln else f"2.2 Flanges shall be ASME B16.5 {flange}." for ln in SPEC_COMMON
        ]
        write(os.path.join(OUT, f"PS-100_rev{rev}.pdf"), f"Pump specification PS-100, revision {rev}", lines)
    write(os.path.join(OUT, "OF-7_rev0.pdf"), "Offer OF-7, revision 0", OFFER)
    print(f"Wrote sample PDFs to {OUT}")


if __name__ == "__main__":
    main()
