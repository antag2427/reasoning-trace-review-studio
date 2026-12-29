"""Run from the source root with python -m pytest browser_checks/save_race.py."""
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import conftest
from test_annotations import as_user, setup_trace_and_reviewers

client = conftest.client
test_db = conftest.test_db


def test_edit_during_save(request):
    client = request.getfixturevalue("client")
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer)
    url = "/annotate/" + trace["current_revision_id"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(5000)

        submissions = []

        def serve(route):
            path = route.request.url.split("localhost", 1)[1]
            if route.request.method == "PUT":
                if route.request.post_data_json["review_note"] == "first edit":
                    page.locator("#review-note").fill("newer edit")
                route.fulfill(json={"annotation": {"version": 1, "id": "fixture"}})
            elif path.endswith("/submit"):
                submissions.append(path)
                route.fulfill(json={"annotation": {"version": 2}})
            else:
                response = client.get(path)
                route.fulfill(status=response.status_code, body=response.content,
                              content_type=response.headers.get("content-type", "text/plain"))

        page.route("**/*", serve)
        page.goto("http://localhost" + url)
        print("document width", page.evaluate("document.documentElement.scrollWidth"))
        page.keyboard.press("n")
        expect(page.locator('input[value="no_error"]')).to_be_checked()
        page.locator("#review-note").fill("first edit")
        page.locator("#save-draft").click()
        expect(page.locator("#annotation-version")).to_have_value("1")
        expect(page.locator("#save-state")).to_have_text("Unsaved changes")
        page.locator("#save-draft").click()
        expect(page.locator("#save-state")).to_contain_text("Draft saved")
        page.locator("#submit-annotation").click()
        page.evaluate("""() => {
            const button = document.querySelector('#confirm-submit');
            button.addEventListener('click', () => {
                window.locked = button.disabled;
                button.click();
            }, {once: true});
        }""")
        page.locator("#confirm-submit").click()
        assert page.evaluate("window.locked")
        expect(page.locator("#save-state")).to_contain_text("Submitted")
        assert len(submissions) == 1
        expect(page.locator("#save-state")).to_have_attribute("data-mode", "saved")
        page.locator("#review-note").fill("revised")
        expect(page.locator("#submit-annotation")).to_be_enabled()
        browser.close()
