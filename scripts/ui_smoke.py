import json
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
from playwright.sync_api import Page, Route, expect, sync_playwright
from seed_telemetry import replay_snapshot, send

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
    dictionaries = Path(__file__).resolve().parents[1] / "frontend/src/shared/i18n"
    for language in ("zh-CN", "de", "fr", "es", "pt-BR", "ru", "en"):
        messages = json.loads((dictionaries / f"{language}.json").read_text())
        page.locator(f'[role="menuitemradio"][lang="{language}"]').click()
        expect(page.locator("html")).to_have_attribute("lang", language)
        page.reload()
        expect(page.locator("html")).to_have_attribute("lang", language)
        expect(page.locator("h1")).to_have_text(messages["auth"]["loginTitle"])
        if language != "en":
            page.get_by_role("button", name=messages["account"]["language"]).click()


def send_message(text: str, trace: str, replay: str) -> str:
    marker = re.search(r"ErivoTest[a-z0-9]+", text)
    dsn = re.search(r"http://(\w+)@127\.0\.0\.1:8431/(\d+)", text)
    assert marker and dsn, "Missing test message or project DSN"
    envelope = f"{BASE}/api/{dsn[2]}/envelope/?sentry_key={dsn[1]}"
    now = datetime.now(UTC)
    ms = int(now.timestamp() * 1000)
    with httpx.Client() as client:
        send(
            client,
            envelope,
            "transaction",
            {
                "type": "transaction",
                "transaction": "POST /checkout",
                "start_timestamp": (now - timedelta(milliseconds=200)).isoformat(),
                "timestamp": now.isoformat(),
                "contexts": {
                    "trace": {"trace_id": trace, "span_id": uuid4().hex[:16], "op": "http.server"}
                },
            },
        )
        segment = {"replay_id": replay, "segment_id": 0, "timestamp": now.isoformat()}
        send(client, envelope, "replay_event", {**segment, "trace_ids": [trace]})
        send(
            client,
            envelope,
            "replay_recording",
            {
                **segment,
                "events": [
                    {"type": 4, "timestamp": ms, "data": {"width": 900, "height": 510}},
                    {
                        "type": 2,
                        "timestamp": ms + 20,
                        "data": {
                            "node": replay_snapshot("checkout"),
                            "initialOffset": {"top": 0, "left": 0},
                        },
                    },
                    {"type": 4, "timestamp": ms + 1000, "data": {"width": 720, "height": 510}},
                ],
            },
        )
    httpx.post(
        f"{BASE}/api/{dsn[2]}/store/",
        params={"sentry_key": dsn[1]},
        json={
            "event_id": uuid4().hex,
            "message": marker[0],
            "level": "error",
            "platform": "javascript",
            "contexts": {"trace": {"trace_id": trace}, "replay": {"replay_id": replay}},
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


def check_event_selection(page: Page) -> None:
    issue_url = page.url
    page.get_by_role("button", name=re.compile("^Actions for ")).click()
    page.get_by_role("menuitem", name="Delete", exact=True).click()
    dialog = page.get_by_role("alertdialog", name="Delete issue?")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    page.keyboard.press("Escape")
    event_id = page.locator("main aside code").first
    expect(event_id).to_have_text(re.compile(r"[a-f0-9]{32}"))
    original = event_id.inner_text()
    incoming = uuid4().hex

    def prepend_event(route: Route) -> None:
        events = route.fetch().json()
        new = {**events[0], "id": incoming, "eventID": incoming}
        route.fulfill(json=[new, *events])

    page.route("**/issues/*/events/?*", prepend_event, times=1)
    page.reload()
    open_new = page.get_by_role("button", name="Open new event", exact=True)
    expect(open_new).to_be_visible()
    expect(event_id).to_have_text(original)
    page.route(
        f"**/events/{incoming}/", lambda route: route.fulfill(json={"id": incoming}), times=1
    )
    open_new.click()
    expect(event_id).to_have_text(incoming)
    expect(page).to_have_url(f"{issue_url}?event={incoming}")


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
    page.get_by_role("button", name="Unresolved", exact=True).click()
    expect(page.get_by_text("All statuses", exact=True)).to_be_visible()
    page.get_by_role("button", name="Reset filters", exact=True).click()
    search = page.get_by_role("combobox", name="Search issues", exact=True)
    expect(search).to_have_value("is:unresolved")
    unresolved = f"is:unresolved {marker}"
    search_issues(page, unresolved)
    expect(issue_link).to_be_visible()
    row = issue_link.locator("xpath=ancestor::tr")
    expect(
        row.get_by_role("img", name="Events in the last 24 hours: 1", exact=True)
    ).to_be_visible()
    row.get_by_role("checkbox").click()
    expect(page.get_by_role("group", name="Selected on this page: 1")).to_be_visible()
    page.get_by_role("button", name="Clear selection", exact=True).click()
    issue_link.click()
    expect(page).to_have_url(issue_url)
    expect(issue_heading).to_be_visible()
    page.go_back()
    expect(issue_link).to_be_focused()
    issue_link.click()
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
        page.get_by_role("button", name="Toggle sidebar", exact=True).click()
        sidebar.get_by_role("button", name="Switch project").click()
        page.get_by_role("option", name="Checkout", exact=True).click()
        expect(page).to_have_url(f"{BASE}/o/{org}/p/checkout")
        expect(sidebar).to_be_hidden()
    finally:
        page.set_viewport_size(desktop_viewport)


def check_investigation(page: Page, org: str, marker: str, trace: str, replay: str) -> None:
    project = f"{BASE}/o/{org}/p/checkout"
    page.goto(f"{project}/discover")
    page.get_by_role("button", name="View records", exact=True).click()
    details = page.get_by_role("button", name="Details", exact=True)
    details.click()
    dialog = page.get_by_role("dialog", name="Errors")
    expect(dialog.get_by_role("button", name="Event payload")).to_be_visible()
    page.keyboard.press("Escape")
    expect(details).to_be_focused()
    details.press("Enter")
    dialog.get_by_role("link", name=re.compile(r"Open issue #\d+")).click()
    expect(page.get_by_role("heading", name=marker)).to_be_visible()
    expect(page).to_have_url(re.compile(r"/issues/\d+\?event=[a-f\d-]+$"))
    page.get_by_role("link", name="Session replay", exact=True).click()
    expect(page).to_have_url(f"{project}/replays/{replay}")
    expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()
    frame = page.locator("main iframe")
    expect(frame).to_be_visible()
    sandbox = frame.get_attribute("sandbox")
    assert sandbox is not None and "allow-scripts" not in sandbox.split()
    expect(frame.content_frame.locator("h1")).to_have_text("[Filtered]")
    page.get_by_role("tab", name="Segments").click()
    page.get_by_role("tab", name="Playback").click()
    endpoint = f"**/api/0/projects/{org}/checkout/traces/{trace}/**"
    page.route(endpoint, lambda route: route.fulfill(status=503, json={"detail": "Unavailable"}))
    page.get_by_role("link", name=trace, exact=True).click()
    expect(page.get_by_text("Unavailable", exact=True)).to_be_visible()
    page.unroute(endpoint)
    page.get_by_role("button", name="Retry", exact=True).click()
    expect(page.get_by_role("link", name="POST /checkout", exact=True)).to_be_visible()
    page.get_by_role("tab", name="Timeline").click()
    expect(page.get_by_text("Service map", exact=True)).to_be_visible()
    page.get_by_role("button", name="Only checkout", exact=True).click()
    page.reload()
    expect(page.get_by_role("tab", name="Timeline")).to_have_attribute("aria-selected", "true")
    expect(page.get_by_role("button", name="Only checkout", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    page.goto(f"{project}/discover")
    page.get_by_role("combobox", name="Data source").select_option("transactions")
    page.get_by_role("tab", name="Records", exact=True).click()
    page.get_by_role("button", name="Run query", exact=True).click()
    details.click()
    link = page.get_by_role("dialog").get_by_role("link", name="Open trace")
    expect(link).to_have_attribute("href", f"/o/{org}/p/checkout/traces/{UUID(trace)}")


def check_management(page: Page, org: str) -> None:
    page.goto(f"{BASE}/o/{org}/p/checkout/alerts")
    expect(page.get_by_text("No rules", exact=True)).to_be_visible()
    page.get_by_role("tab", name="Incidents").click()
    expect(page.get_by_text("No incidents", exact=True)).to_be_visible()
    page.get_by_role("tab", name="Deliveries").click()
    expect(page.get_by_text("No deliveries yet", exact=True)).to_be_visible()
    page.goto(f"{BASE}/o/{org}/teams")
    create = page.get_by_role("button", name="Create team")
    create.click()
    page.fill("#team-name", "Payments")
    page.fill("#team-slug", "payments")
    page.get_by_role("dialog").get_by_role("button", name="Create", exact=True).click()
    expect(create).to_be_focused()
    page.get_by_role("tab", name="Project access").click()
    access = page.get_by_role("table", name="Project access")
    expect(access).to_contain_text("Payments")
    expect(access).to_contain_text("checkout")
    search = page.get_by_role("textbox", name="Find a project")
    search.fill("unknown")
    expect(access).to_contain_text("No matches")
    page.get_by_role("button", name="Clear", exact=True).click()
    expect(search).to_be_focused()
    expect(access).to_contain_text("checkout")


def check_dashboards(page: Page, org: str) -> None:
    page.goto(f"{BASE}/o/{org}/dashboards")
    page.get_by_role("link", name=re.compile("Service overview")).click()
    page.fill("#dashboard-name", "API health")
    page.get_by_role("button", name="Save", exact=True).click()
    heading = page.get_by_role("heading", name="API health", exact=True)
    back = page.get_by_role("link", name="Back to dashboards")
    expect(heading).to_be_visible()
    back.click()
    mine = page.get_by_role("tab", name="Mine")
    search = page.get_by_role("textbox", name="Search dashboards and widgets")
    mine.click()
    expect(mine).to_have_attribute("aria-selected", "true")
    search.fill("API")
    page.wait_for_url(lambda url: parse_qs(urlsplit(url).query).get("query") == ["API"])
    page.get_by_role("link", name=re.compile("API health")).click()
    expect(heading).to_be_visible()
    page.reload()
    back.click()
    expect(mine).to_have_attribute("aria-selected", "true")
    expect(search).to_have_value("API")
    search.fill("unknown")
    expect(page.get_by_text("No matches", exact=True)).to_be_visible()
    page.get_by_role("button", name="Reset filters").click()
    expect(search).to_have_value("")
    expect(page.get_by_role("link", name=re.compile("API health"))).to_be_visible()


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
    trace = uuid4().hex
    replay = uuid4().hex
    marker = send_message(dialog.text_content() or "", trace, replay)
    expect(dialog).to_contain_text("Test message processed", timeout=20000)
    screenshot(page, "received")
    dialog.get_by_role("link", name="View issue").click()
    expect(page.locator("body")).to_contain_text(marker)
    page.wait_for_url("**/issues/*")
    page.wait_for_timeout(800)
    screenshot(page, "issue")
    check_event_selection(page)
    check_issue_workflow(page, org, marker)
    check_investigation(page, org, marker, trace, replay)
    check_management(page, org)
    check_dashboards(page, org)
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
