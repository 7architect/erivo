import os
import re
import secrets
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
from playwright.sync_api import Page, expect, sync_playwright

BASE = "http://127.0.0.1:8431"


def screenshot(page: Page, name: str) -> None:
    if output := os.getenv("ERIVO_SCREENSHOTS"):
        page.screenshot(path=Path(output) / f"{name}.png", animations="disabled")


def credentials_and_org() -> tuple[dict[str, str], str]:
    slug = "northwind-" + secrets.token_hex(3)
    credentials = {"email": f"{slug}@example.test", "password": secrets.token_urlsafe(24)}
    with httpx.Client(base_url=BASE + "/api/0/") as api:
        api.post("auth/register/", json=credentials).raise_for_status()
        token = api.post("auth/login/", json=credentials).raise_for_status().json()["token"]
        api.post(
            "organizations/",
            headers={"Authorization": f"Bearer {token}"},
            json={"name": "Northwind", "slug": slug},
        ).raise_for_status()
    return credentials, slug


def check_languages(page: Page) -> None:
    page.goto(BASE + "/login")
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.get_by_role("heading", name="Sign in to ERIVO")).to_be_visible()
    screenshot(page, "login-after")
    page.get_by_role("button", name="Interface language").click()
    expect(page.get_by_role("menuitemradio")).to_have_count(7)
    screenshot(page, "languages")
    page.get_by_text("简体中文", exact=True).click()
    expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
    page.reload()
    expect(page.locator("h1")).to_contain_text("登录")
    page.get_by_role("button", name="界面语言").click()
    page.get_by_role("menuitemradio", name="English").click()
    expect(page.locator("html")).to_have_attribute("lang", "en")


def send_message(text: str) -> str:
    marker = re.search(r"ErivoTest[a-z0-9]+", text)
    dsn = re.search(r"http://(\w+)@127\.0\.0\.1:8431/(\d+)", text)
    assert marker and dsn, "Missing test message or project DSN"
    httpx.post(
        f"{BASE}/api/{dsn[2]}/store/",
        params={"sentry_key": dsn[1]},
        json={
            "event_id": uuid4().hex,
            "message": marker[0],
            "level": "error",
            "platform": "javascript",
        },
    ).raise_for_status()
    return marker[0]


def search_issues(page: Page, query: str) -> None:
    search = page.get_by_role("search").get_by_role("combobox", name="Search issues", exact=True)
    search.fill(query)
    search.press("Enter")
    page.wait_for_url(lambda url: parse_qs(urlsplit(url).query).get("query") == [query])


def check_no_horizontal_overflow(page: Page) -> None:
    widths = page.evaluate("""() => ({
        viewport: document.documentElement.clientWidth,
        document: document.documentElement.scrollWidth,
        body: document.body.scrollWidth,
    })""")
    assert max(widths["document"], widths["body"]) <= widths["viewport"], (page.url, widths)


def check_issue_workflow(page: Page, org: str, marker: str) -> None:
    issue_url = page.url.split("?", 1)[0]
    issues_url = f"{BASE}/o/{org}/issues"
    issue_link = page.get_by_role("link", name=marker, exact=True)
    issue_heading = page.get_by_role("heading", name=marker, exact=True)
    status = page.get_by_role("main").get_by_role("status")
    reopen = page.get_by_role("button", name="Reopen", exact=True)
    back = page.get_by_role("link", name="Back to Issues", exact=True)

    page.goto(issues_url)
    expect(issue_link).to_be_visible()
    unresolved = f"is:unresolved {marker}"
    search_issues(page, unresolved)
    expect(issue_link).to_be_visible()
    issue_link.click()
    expect(page).to_have_url(issue_url)
    expect(issue_heading).to_be_visible()
    expect(status).to_have_text("Unresolved")

    page.get_by_role("button", name="Ignore", exact=True).click()
    page.get_by_role("menuitem", name="Indefinitely", exact=True).click()
    expect(status).to_have_text("Ignored")
    reopen.click()
    expect(status).to_have_text("Unresolved")
    page.get_by_role("button", name="Resolve now", exact=True).click()
    expect(status).to_have_text("Resolved")

    back.click()
    expect(page.get_by_role("combobox", name="Search issues", exact=True)).to_have_value(unresolved)
    expect(page.get_by_text("No issues found", exact=True)).to_be_visible()
    expect(issue_link).to_have_count(0)
    search_issues(page, f"is:resolved {marker}")
    expect(issue_link).to_be_visible()
    issue_link.click()
    expect(page).to_have_url(issue_url)
    expect(status).to_have_text("Resolved")
    reopen.click()
    expect(status).to_have_text("Unresolved")

    desktop_viewport = page.viewport_size
    assert desktop_viewport is not None
    page.set_viewport_size({"width": 360, "height": 800})
    try:
        expect(issue_heading).to_be_visible()
        check_no_horizontal_overflow(page)
        page.get_by_role("button", name="Toggle sidebar", exact=True).click()
        sidebar = page.get_by_role("dialog", name="Sidebar", exact=True)
        expect(sidebar).to_be_visible()
        sidebar.get_by_role("link", name="Issues", exact=True).click()
        expect(sidebar).to_be_hidden()
        expect(page).to_have_url(issues_url)
        expect(issue_link).to_be_visible()
        check_no_horizontal_overflow(page)
    finally:
        page.set_viewport_size(desktop_viewport)


def check_setup(page: Page) -> None:
    credentials, org = credentials_and_org()
    page.fill("#login-email", credentials["email"])
    page.fill("#login-password", credentials["password"])
    page.locator('button[form="login"]').click()
    page.wait_for_url(lambda url: "/login" not in url)
    page.goto(f"{BASE}/o/{org}/projects")
    page.get_by_role("button", name="Create project").first.click()
    page.fill("#project-name", "Checkout")
    page.fill("#project-slug", "checkout")
    page.locator('button[form="create-project"]').click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Waiting for your test message")
    page.wait_for_timeout(800)
    screenshot(page, "setup-after")
    marker = send_message(dialog.text_content() or "")
    expect(dialog).to_contain_text("Test message processed", timeout=20000)
    screenshot(page, "received")
    dialog.get_by_role("link", name="View issue").click()
    expect(page.locator("body")).to_contain_text(marker)
    page.wait_for_url("**/issues/*")
    page.wait_for_timeout(800)
    screenshot(page, "issue")
    check_issue_workflow(page, org, marker)
    page.goto(f"{BASE}/account")
    expect(page.get_by_text("Account security", exact=True)).to_be_visible()
    screenshot(page, "security")


def main() -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 1440, "height": 940})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.set_default_timeout(12000)
        check_languages(page)
        check_setup(page)
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
