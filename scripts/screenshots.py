"""Capture the README screenshots by driving the review UI through the bid package.

Start the API and UI first (scripts/demo.sh), then:

    pip install playwright && playwright install chromium
    python scripts/screenshots.py            # writes docs/screenshots/*.png

Uses whichever model the API runs with; the README images come from Claude on Bedrock.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "evals" / "samples"

# Same order as the "bid" eval package: documents arrive the way they would in a real tender.
UPLOADS = [
    ("PS-200_revA.pdf", "spec", "PS-200", "A", ""),
    ("OF-12_rev0.pdf", "offer", "OF-12", "0", "Acme Pumps"),
    ("PS-200_revB.pdf", "spec", "PS-200", "B", ""),
    ("OF-12_rev1.pdf", "offer", "OF-12", "1", ""),
    ("OF-15_rev0.pdf", "offer", "OF-15", "0", "Borealis Flow"),
]
QUESTION = "What changed between rev A and rev B, and does it affect the offer?"


def shoot_section(page: Page, title: str, out: Path, stop: str | None = None) -> None:
    """Screenshot from an h2 down to the next h2, the end of main, or the bottom of `stop`."""
    box = page.evaluate(
        """([title, stop]) => {
          const hs = [...document.querySelectorAll('main h2')];
          const h = hs.find(e => e.textContent.trim() === title);
          const next = hs[hs.indexOf(h) + 1];
          const main = document.querySelector('main').getBoundingClientRect();
          const top = h.getBoundingClientRect().top + scrollY - 16;
          const end = stop ? document.querySelector(stop).getBoundingClientRect().bottom + scrollY + 16
                    : next ? next.getBoundingClientRect().top + scrollY - 24
                    : main.bottom + scrollY;
          return {x: main.left, y: top, width: main.width, height: end - top};
        }""",
        [title, stop],
    )
    page.screenshot(path=str(out), clip=box, full_page=True)
    print("wrote", out.relative_to(ROOT))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ui", default="http://localhost:3000")
    ap.add_argument("--out", default=str(ROOT / "docs" / "screenshots"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        page = browser.new_page(
            viewport={"width": 1280, "height": 900}, device_scale_factor=2
        )
        page.goto(args.ui, wait_until="networkidle")
        # Keep the sticky top bar and the Next.js dev badge out of full-page captures.
        page.add_style_tag(
            content=".topbar { position: static !important; } nextjs-portal { display: none !important; }"
        )

        page.fill("input[name=name]", "Hydrocarbon transfer pumps")
        page.click("button:text-is('New tender')")
        page.wait_for_selector("input[type=file]")

        for filename, role, doc, rev, vendor in UPLOADS:
            page.set_input_files("input[type=file]", str(SAMPLES / filename))
            page.select_option("select[name=role]", role)
            page.fill("input[name=doc_number]", doc)
            page.fill("input[name=vendor]", vendor)
            page.fill("input[name=revision]", rev)
            page.click("button:text-is('Upload')")
            page.wait_for_selector(f"td:text-is('{filename}')", timeout=120_000)
            # The form resets after each upload; let it settle before filling it again.
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(500)

        page.click("button:text-is('Run compliance check')")
        page.wait_for_selector("h2:text-is('Bid comparison')", timeout=900_000)
        page.wait_for_load_state("networkidle")
        shoot_section(page, "Bid comparison", out / "bid-comparison.png")

        # Open the first cited verdict to show the spec clause and the highlighted evidence.
        rows = page.locator("button.link")
        for i in range(rows.count()):
            rows.nth(i).click()
            if page.locator(".page-view img").count() >= 2:
                break
            rows.nth(i).click()
        page.wait_for_function(
            "[...document.querySelectorAll('.page-view img')].every(i => i.complete && i.naturalWidth > 0)"
        )
        view = page.locator("tr:has(.page-view)")
        cited = view.locator("xpath=preceding-sibling::tr[1]")
        top = cited.bounding_box()
        bottom = view.bounding_box()
        main_box = page.locator("main").bounding_box()
        page.screenshot(
            path=str(out / "verdict-evidence.png"),
            full_page=True,
            clip={
                "x": main_box["x"],
                "y": top["y"] - 8 + page.evaluate("scrollY"),
                "width": main_box["width"],
                "height": min(bottom["y"] + bottom["height"] - top["y"] + 16, 760),
            },
        )
        print("wrote", (out / "verdict-evidence.png").relative_to(ROOT))

        letter_buttons = page.locator(
            "h2:text-is('Clarification letter') + .row button"
        )
        letter_buttons.first.click()
        page.wait_for_selector(".card.letter", timeout=600_000)
        shoot_section(page, "Clarification letter", out / "clarification-letter.png")

        page.fill(".ask-input", QUESTION)
        page.click(".ask-form button.primary")
        page.wait_for_selector(".ask-result", timeout=600_000)
        page.locator(".g-node").first.wait_for()
        page.wait_for_load_state("networkidle")
        shoot_section(
            page,
            "Ask the tender",
            out / "ask-the-tender.png",
            stop=".ask-result > .card:has(.graph-wrap)",
        )

        browser.close()


if __name__ == "__main__":
    main()
