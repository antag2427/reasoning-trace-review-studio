"""Extra browser coverage for the review and result screens."""

import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_job_feedback():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_content('<pre id="generation-result"></pre><pre id="problem-result"></pre>')
        page.add_style_tag(path=ROOT / "app/static/app.css")
        page.add_script_tag(path=ROOT / "app/static/results.js")
        payload = {
            "requested": 200,
            "succeeded": 165,
            "failed": 2,
            "skipped": 3,
            "status": "running",
            "items": [{"error": None}] * 200,
        }
        page.locator("#generation-result").evaluate(
            "(e,x)=>e.textContent=JSON.stringify(x)", payload
        )
        report = page.locator(".job-report").first
        expect(report).to_contain_text("30 remaining")
        expect(report.locator("progress")).to_have_attribute("value", "170")
        expect(page.locator("#generation-result")).to_be_hidden()
        report.get_by_role("button", name="Technical details").click()
        assert json.loads(page.inner_text("#generation-result")) == payload
        page.locator("#problem-result").evaluate(
            """e=>e.textContent=JSON.stringify({accepted:2,rejected:1,errors:['<img src=x>']})"""
        )
        expect(page.locator(".job-report").last).to_contain_text("2 accepted")
        expect(page.locator("#problem-result")).to_be_hidden()
        assert json.loads(page.inner_text("#problem-result"))["accepted"] == 2
        expect(page.locator("img")).to_have_count(0)
        page.locator("#problem-result").evaluate("e=>e.textContent='Import failed'")
        expect(page.locator(".job-report").last.get_by_role("status")).to_have_text("Import failed")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
