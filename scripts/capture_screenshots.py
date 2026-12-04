"""Take the README screenshots from the running UI with Playwright (Part 2).

    pip install '.[screenshots]' && playwright install chromium
    python scripts/seed_demo.py                 # load demo documents first
    python scripts/run_eval.py                  # so the Evaluation page has data
    python scripts/capture_screenshots.py --ui http://127.0.0.1:8501

Writes PNG files to docs/screenshots/. They are real captures of the running app; nothing
is drawn or edited. Selectors follow Streamlit's accessible labels; if a Streamlit upgrade
changes them, adjust the helpers below.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

OUT = Path(__file__).resolve().parents[1] / "docs" / "screenshots"


def settle(page: Page, extra_ms: int = 800) -> None:
    """Wait until Streamlit stops showing its 'running' indicator."""
    page.wait_for_load_state("networkidle")
    page.locator('[data-testid="stStatusWidget"]').wait_for(state="hidden", timeout=180_000)
    page.wait_for_timeout(extra_ms)


def sign_in(page: Page, ui: str, user: str, tenant: str, role: str, groups: str = "") -> None:
    page.goto(ui)
    settle(page)
    if page.get_by_role("button", name="Sign out").count():
        page.get_by_role("button", name="Sign out").click()
        settle(page)
    page.get_by_label("User id").fill(user)
    page.get_by_label("Tenant").fill(tenant)
    roles = page.get_by_label("Roles")
    # Clear the default selection, then pick the role.
    for clear in page.locator('[data-testid="stMultiSelect"] [aria-label^="Remove"]').all():
        clear.click()
    roles.click()
    page.get_by_role("option", name=role).click()
    page.keyboard.press("Escape")
    if groups:
        page.get_by_label("Groups (comma-separated)").fill(groups)
    page.get_by_role("button", name="Sign in").click()
    settle(page)


def shot(page: Page, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
    print("saved", OUT / f"{name}.png")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--ui", default="http://127.0.0.1:8501")
    a = p.parse_args()
    ui = a.ui.rstrip("/")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)

        page.goto(ui)
        settle(page)
        shot(page, "01_sign_in")

        sign_in(page, ui, "analyst", "corvane", "viewer")
        page.goto(f"{ui}/Documents")
        settle(page)
        shot(page, "02_documents")

        page.goto(f"{ui}/Ask")
        settle(page)
        page.get_by_placeholder("Ask about your documents").fill(
            "How long are Orion sync logs kept, and how does that compare with the company-wide log retention period?"
        )
        page.keyboard.press("Enter")
        settle(page, 1500)
        shot(page, "03_ask_with_citations")

        page.get_by_placeholder("Ask about your documents").fill("What did the vendor security review conclude about Pellucid?")
        page.keyboard.press("Enter")
        settle(page, 1500)
        shot(page, "04_injected_document_contained")

        page.goto(f"{ui}/Agents")
        settle(page)
        page.get_by_label("Task").fill("Compare corvane_data_retention_policy and corvane_product_spec_orion on log retention.")
        page.get_by_role("button", name="Run").click()
        settle(page, 1500)
        shot(page, "05_agent_trace")

        sign_in(page, ui, "editor", "corvane", "contributor")
        page.goto(f"{ui}/Agents")
        settle(page)
        page.get_by_label("Task").fill("Please delete corvane_onboarding_guide, it is outdated.")
        page.get_by_role("button", name="Run").click()
        settle(page, 1000)
        shot(page, "06_agent_waiting_for_approval")

        sign_in(page, ui, "root", "corvane", "admin")
        page.goto(f"{ui}/Evaluation")
        settle(page, 1500)
        shot(page, "07_evaluation")

        page.goto(f"{ui}/Operations")
        settle(page, 1000)
        shot(page, "08_operations")
        browser.close()


if __name__ == "__main__":
    main()
