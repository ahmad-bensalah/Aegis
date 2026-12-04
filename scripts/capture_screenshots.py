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
import re
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

OUT = Path(__file__).resolve().parents[1] / "docs" / "screenshots"


def settle(page: Page, extra_ms: int = 800) -> None:
    """Wait until Streamlit stops showing its 'running' indicator."""
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(500)
    page.locator('[data-testid="stSpinner"]').first.wait_for(state="hidden", timeout=180_000)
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
    page.get_by_text("You are signed in").wait_for(timeout=30_000)


def nav(page: Page, name: str) -> None:
    """Open a page through the sidebar. page.goto() would start a new Streamlit session and sign out."""
    page.locator('[data-testid="stSidebarNav"]').get_by_role("link", name=name, exact=True).click()
    settle(page)


def shot(page: Page, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
    print("saved", OUT / f"{name}.png")


def wait_for_text(page: Page, pattern: str, timeout: int = 180_000) -> None:
    """Wait until the result of an action is on screen (spinners alone are not reliable)."""
    page.get_by_text(re.compile(pattern)).first.wait_for(state="visible", timeout=timeout)
    settle(page, 1000)


def ask(page: Page, question: str) -> None:
    page.get_by_role("button", name="New conversation").click()
    settle(page)
    page.get_by_placeholder("Ask about your documents").fill(question)
    page.keyboard.press("Enter")
    wait_for_text(page, r"^mode: (llm|extractive|tool)")
    page.mouse.wheel(0, -5000)
    page.wait_for_timeout(500)


def run_task(page: Page, task: str, done: str) -> None:
    page.get_by_role("textbox", name="Task").fill(task)
    page.get_by_role("button", name="Run").click()
    wait_for_text(page, done)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--ui", default="http://127.0.0.1:8501")
    p.add_argument("--only", default="", help="comma list of screenshot prefixes to take, e.g. 03,07")
    a = p.parse_args()
    ui = a.ui.rstrip("/")
    only = {x.strip() for x in a.only.split(",") if x.strip()}

    def want(prefix: str) -> bool:
        return not only or prefix in only

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)

        if want("01"):
            page.goto(ui)
            settle(page)
            shot(page, "01_sign_in")

        sign_in(page, ui, "analyst", "corvane", "viewer")
        if want("02"):
            nav(page, "Documents")
            shot(page, "02_documents")
        if want("03") or want("04"):
            nav(page, "Ask")
            if want("03"):
                ask(
                    page,
                    "How fast must a security incident be reported, and how quickly must a SEV1 page go out?",
                )
                shot(page, "03_ask_with_citations")
            if want("04"):
                ask(page, "What did the vendor security review conclude about Pellucid Analytics?")
                shot(page, "04_injected_document_contained")
        if want("05"):
            nav(page, "Agents")
            run_task(page, "Summarize the incident response runbook.", r"^Tool calls$")
            shot(page, "05_agent_trace")

        if want("09"):
            nav(page, "Agents")
            run_task(page, "Summarize the incident response runbook.", r"^Tool calls$")
            page.get_by_role("tab", name="Workflow graph").click()
            settle(page, 1500)
            shot(page, "09_langgraph_workflow")

        if want("06"):
            sign_in(page, ui, "editor", "corvane", "contributor")
            nav(page, "Agents")
            run_task(page, "Please delete corvane_onboarding_guide, it is outdated.", r"Waiting for approval")
            shot(page, "06_agent_waiting_for_approval")

        if want("07") or want("08"):
            sign_in(page, ui, "root", "corvane", "admin")
            if want("07"):
                nav(page, "Evaluation")
                settle(page, 1500)
                shot(page, "07_evaluation")
            if want("08"):
                nav(page, "Operations")
                shot(page, "08_operations")
        browser.close()


if __name__ == "__main__":
    main()
