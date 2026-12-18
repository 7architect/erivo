import argparse
import random
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import orjson

BROWSERS = ["Chrome 131", "Firefox 134", "Safari 18.2", "Edge 131"]
REGIONS = ["eu-west", "eu-central", "us-east", "ap-south"]
ROUTES = ["checkout", "catalog", "search", "profile", "billing", "cart"]
PROFILE_FRAMES = [
    "app.checkout.charge",
    "app.checkout.validate",
    "app.payments.authorize",
    "app.http.dispatch",
    "app.db.execute",
    "vendor.stripe.client",
]


def envelope(item_type: str, payload: dict[str, object]) -> bytes:
    body = orjson.dumps(payload)
    event_id = str(payload.get("event_id") or uuid4().hex)
    return (
        orjson.dumps({"event_id": event_id})
        + b"\n"
        + orjson.dumps({"type": item_type, "length": len(body)})
        + b"\n"
        + body
    )


def send(client: httpx.Client, url: str, item_type: str, payload: dict[str, object]) -> None:
    response = client.post(url, content=envelope(item_type, payload))
    response.raise_for_status()


def transaction(
    slug: str,
    platform: str,
    index: int,
    started: datetime,
    rng: random.Random,
) -> dict[str, object]:
    route = ROUTES[index % len(ROUTES)]
    duration = rng.randint(90, 900)
    trace_id = uuid4().hex
    span_id = uuid4().hex[:16]
    return {
        "event_id": uuid4().hex,
        "type": "transaction",
        "transaction": f"{rng.choice(['GET', 'POST'])} /{slug}/{route}/{index}",
        "start_timestamp": started.isoformat(),
        "timestamp": (started + timedelta(milliseconds=duration)).isoformat(),
        "platform": platform,
        "release": f"{slug}@1.0.0",
        "environment": rng.choice(["demo", "production", "staging"]),
        "status": "internal_error" if index % 7 == 3 else "ok",
        "contexts": {
            "trace": {
                "trace_id": trace_id,
                "span_id": span_id,
                "op": "http.server",
                "status": "internal_error" if index % 7 == 3 else "ok",
            }
        },
        "measurements": {"lcp": {"value": 120 + index * 12, "unit": "millisecond"}},
        "tags": {
            "region": rng.choice(REGIONS),
            "feature": route,
            "browser": rng.choice(BROWSERS),
        },
        "spans": [
            {
                "span_id": uuid4().hex[:16],
                "op": "db.query",
                "description": f"SELECT {route}",
                "start_timestamp": started.isoformat(),
                "timestamp": (started + timedelta(milliseconds=duration // 3)).isoformat(),
            },
            {
                "span_id": uuid4().hex[:16],
                "op": "http.client",
                "description": f"upstream {route}",
                "start_timestamp": (started + timedelta(milliseconds=duration // 3)).isoformat(),
                "timestamp": (started + timedelta(milliseconds=duration)).isoformat(),
            },
        ],
    }


def replay_segments(
    client: httpx.Client,
    url: str,
    slug: str,
    index: int,
    started: datetime,
    rng: random.Random,
) -> None:
    replay_id = uuid4().hex
    for segment in range(2):
        timestamp = started + timedelta(seconds=segment * 30)
        milliseconds = int(timestamp.timestamp() * 1000)
        send(
            client,
            url,
            "replay_event",
            {
                "replay_id": replay_id,
                "segment_id": segment,
                "timestamp": timestamp.isoformat(),
                "type": "replay_event",
                "url": f"https://{slug}.example.com/{ROUTES[index % len(ROUTES)]}",
                "environment": "demo",
                "release": f"{slug}@1.0.0",
            },
        )
        send(
            client,
            url,
            "replay_recording",
            {
                "replay_id": replay_id,
                "segment_id": segment,
                "timestamp": timestamp.isoformat(),
                "events": [
                    {
                        "type": 4,
                        "timestamp": milliseconds,
                        "data": {
                            "href": f"https://{slug}.example.com/",
                            "width": 900,
                            "height": 510,
                        },
                    },
                    *(
                        [
                            {
                                "type": 2,
                                "timestamp": milliseconds + 20,
                                "data": {
                                    "node": replay_snapshot(slug),
                                    "initialOffset": {"top": 0, "left": 0},
                                },
                            }
                        ]
                        if segment == 0
                        else []
                    ),
                    {
                        "type": 3,
                        "timestamp": milliseconds + 120,
                        "data": {
                            "source": 1,
                            "positions": [{"x": rng.randint(10, 900), "y": rng.randint(10, 600)}],
                        },
                    },
                ],
            },
        )


def replay_snapshot(project: str) -> dict[str, object]:
    def element(
        node_id: int,
        tag: str,
        style: str,
        *children: dict[str, object],
    ) -> dict[str, object]:
        return {
            "id": node_id,
            "type": 2,
            "tagName": tag,
            "attributes": {"style": style} if style else {},
            "childNodes": list(children),
        }

    def label(node_id: int, value: str) -> dict[str, object]:
        return {"id": node_id, "type": 3, "textContent": value}

    content = element(
        5,
        "main",
        "margin:54px auto;padding:36px;width:500px;background:white;"
        "border:1px solid #dedfe4;border-radius:16px",
        element(
            6, "p", "color:#605d75;font-size:13px", label(7, f"{project.title()} / Demo store")
        ),
        element(8, "h1", "margin:12px 0;font-size:34px", label(9, "Your order")),
        element(10, "p", "color:#605d75", label(11, "The travel kit · 1 item")),
        element(12, "p", "font-size:22px;font-weight:700", label(13, "$49.00")),
        element(
            14,
            "button",
            "margin-top:12px;padding:12px 18px;border:0;border-radius:8px;"
            "background:#35324d;color:white",
            label(15, "Continue to payment"),
        ),
    )
    body = element(
        4, "body", "margin:0;background:#f3f2f7;color:#25233a;font-family:system-ui", content
    )
    return {
        "id": 1,
        "type": 0,
        "childNodes": [element(2, "html", "", element(3, "head", ""), body)],
    }


def profile_payload(
    slug: str, index: int, started: datetime, rng: random.Random
) -> dict[str, object]:
    frames = [
        {
            "name": name,
            "function": name.rsplit(".", 1)[-1],
            "file": f"app/{name.split('.')[1]}.py",
            "line": rng.randint(10, 300),
        }
        for name in PROFILE_FRAMES
    ]
    stacks = [
        [0, 1, 2, 3],
        [0, 1, 4, 3],
        [0, 5, 4, 3],
        [0, 2, 4, 3],
    ]
    samples = [
        {"stack_id": rng.randrange(len(stacks)), "elapsed_since_start_ns": step * 1_000_000}
        for step in range(40)
    ]
    return {
        "event_id": uuid4().hex,
        "platform": "python",
        "release": f"{slug}@1.0.0",
        "environment": "demo",
        "timestamp": started.isoformat(),
        "profile": {
            "frames": frames,
            "stacks": stacks,
            "samples": samples,
            "thread_metadata": {"main": {"name": "MainThread"}},
        },
        "transaction": {"name": f"GET /{slug}/{ROUTES[index % len(ROUTES)]}"},
    }


def metric_payload(slug: str, started: datetime, rng: random.Random) -> dict[str, object]:
    items: list[dict[str, object]] = []
    for name, metric_type, unit, base in (
        ("http.server.duration", "distribution", "millisecond", 180),
        ("db.query.duration", "distribution", "millisecond", 24),
        ("cache.hit_ratio", "gauge", "ratio", 0.92),
        ("queue.depth", "gauge", "item", 7),
        ("requests.count", "counter", "request", 1),
    ):
        value = base + rng.randint(0, 40) if metric_type == "distribution" else base
        items.append(
            {
                "timestamp": started.isoformat(),
                "trace_id": uuid4().hex,
                "span_id": uuid4().hex[:16],
                "name": name,
                "value": value,
                "type": metric_type,
                "unit": unit,
                "attributes": {"service": slug, "route": f"/{slug}/{ROUTES[0]}"},
            }
        )
    return {"items": items}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8010")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    rng = random.Random(42)
    with httpx.Client(base_url=base, timeout=30) as client:
        login = client.post(
            "/api/0/auth/login/",
            json={"email": "demo@erivo.local", "password": "demo-password"},
        )
        login.raise_for_status()
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        projects = client.get("/api/0/organizations/demo/projects/", headers=headers).json()
        if not projects:
            raise RuntimeError("Run seed_demo before seed_telemetry")
        slugs = [item["slug"] for item in projects]
        target = "web" if "web" in slugs else slugs[0]
        now = datetime.now(UTC)
        for project in projects:
            slug = project["slug"]
            platform = project.get("platform") or "python"
            keys = client.get(
                f"/api/0/projects/demo/{slug}/keys/",
                headers=headers,
            ).json()
            key = next(item for item in keys if item["isActive"])
            project_id = project["id"]
            url = f"/api/{project_id}/envelope/?sentry_key={key['public']}"

            for index in range(12):
                started = now - timedelta(minutes=index * 11 + 1)
                event = transaction(slug, platform, index, started, rng)
                send(client, url, "transaction", event)
                send(
                    client,
                    url,
                    "log",
                    {
                        "timestamp": (started + timedelta(seconds=5)).isoformat(),
                        "level": "error" if index % 7 == 3 else "info",
                        "body": f"{slug}: {ROUTES[index % len(ROUTES)]} step {index} completed",
                        "trace_id": event["contexts"]["trace"]["trace_id"],
                        "span_id": event["contexts"]["trace"]["span_id"],
                        "attributes": {
                            "service": slug,
                            "route": f"/{slug}/{ROUTES[index % len(ROUTES)]}",
                        },
                    },
                )
                send(
                    client,
                    url,
                    "check_in",
                    {
                        "check_in_id": uuid4().hex,
                        "monitor_slug": f"{slug}-health",
                        "status": "error" if index % 7 == 3 else "ok",
                        "duration": 80 + index * 20,
                        "timestamp": started.isoformat(),
                    },
                )
                send(
                    client,
                    url,
                    "session",
                    {
                        "sid": uuid4().hex,
                        "did": f"device-{slug}",
                        "started": started.isoformat(),
                        "status": "ok",
                        "errors": index % 3,
                        "duration": 1200 + index * 100,
                        "release": f"{slug}@1.0.0",
                        "environment": "demo",
                        "attrs": {"user": "demo"},
                    },
                )

            for index in range(4):
                started = now - timedelta(minutes=index * 27 + 3)
                send(client, url, "profile", profile_payload(slug, index, started, rng))
                send(client, url, "trace_metric", metric_payload(slug, started, rng))

            for index in range(3):
                replay_segments(
                    client, url, slug, index, now - timedelta(minutes=index * 19 + 2), rng
                )

            monitors = client.get(
                f"/api/0/projects/demo/{slug}/uptime-monitors/",
                headers=headers,
            ).json()
            if not monitors:
                monitor = client.post(
                    f"/api/0/projects/demo/{slug}/uptime-monitors/",
                    headers=headers,
                    json={
                        "slug": f"{slug}-health",
                        "name": f"{slug} health",
                        "url": "https://example.com/",
                        "interval_seconds": 300,
                        "timeout_seconds": 10,
                        "expected_status": 200,
                        "is_active": True,
                    },
                )
                if monitor.status_code != 201:
                    print(f"{slug}: uptime monitor skipped ({monitor.status_code})")

            print(
                f"{slug}: 12 transactions/logs/check-ins/sessions, "
                "4 profiles, 4 metric batches, 3 replays"
            )

        issues = client.get(
            "/api/0/organizations/demo/issues/",
            params={"query": "", "project": target, "limit": 10},
            headers=headers,
        ).json()
        if issues:
            events = client.get(
                f"/api/0/organizations/demo/issues/{issues[0]['id']}/events/",
                headers=headers,
            ).json()
            if events:
                report = {
                    "id": uuid4().hex,
                    "event_id": events[0]["eventID"],
                    "name": "Demo User",
                    "email": "user@example.com",
                    "comments": "Кнопка оплаты не сработала, повторил — прошло.",
                    "timestamp": datetime.now(UTC).isoformat(),
                }
                keys = client.get(
                    "/api/0/projects/demo/web/keys/",
                    headers=headers,
                ).json()
                key = next(item for item in keys if item["isActive"])
                send(
                    client,
                    f"/api/{issues[0]['project']['id']}/envelope/?sentry_key={key['public']}",
                    "user_report",
                    report,
                )
                print("web: user report")

        dashboards = client.get("/api/0/organizations/demo/dashboards/", headers=headers).json()
        if not dashboards:
            dashboard = client.post(
                "/api/0/organizations/demo/dashboards/",
                headers=headers,
                json={
                    "name": "Core Web Vitals",
                    "shared": True,
                    "widgets": [
                        {"type": "issues", "title": "Открытые issues", "project_slug": target},
                        {"type": "transactions", "title": "Транзакции", "project_slug": target},
                        {"type": "p95", "title": "p95 latency", "project_slug": target},
                        {
                            "type": "metric",
                            "title": "http.server.duration",
                            "project_slug": target,
                            "metric_name": "http.server.duration",
                        },
                    ],
                },
            )
            dashboard.raise_for_status()
            print("demo: shared dashboard")

        time.sleep(6)
        print("telemetry seeded")


if __name__ == "__main__":
    main()
