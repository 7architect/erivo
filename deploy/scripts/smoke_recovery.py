"""Probe the local API inside a disposable Lite or Pro container."""

import os
import sys
import time

import httpx
import orjson

ORIGIN = "http://127.0.0.1:8000"
PROJECT = "/api/0/projects/demo/app/"
BEFORE = f"{int(os.environ['SMOKE_MARKER']):032x}"
EVENT_IDS = {"first": BEFORE, "restored": "b" * 32, "postgres": "c" * 32, "valkey": "d" * 32}


def check_event(api: httpx.Client, event_id: str) -> None:
    event = f"{PROJECT}events/{event_id}/"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        response = api.get(event)
        if response.status_code != 404:
            if response.raise_for_status().json()["message"] != f"probe-{event_id}":
                raise AssertionError("Unexpected event after recovery")
            files = api.get(event + "attachments/").raise_for_status().json()
            if files:
                (attachment,) = files
                data = api.get(event + "attachments/" + attachment["id"] + "/")
                if data.raise_for_status().content != event_id.encode():
                    raise AssertionError("Attachment contents changed")
                return
        time.sleep(0.25)
    raise TimeoutError(f"Event or attachment missing for {event_id}")


def probe(api: httpx.Client, profile: str, stage: str) -> None:
    credentials = {"email": "owner@example.test", "password": os.environ["SMOKE_PASSWORD"]}
    setup = api.get("/api/0/auth/options/").raise_for_status().json()["setup"]
    if setup != (profile == "lite" and stage == "first"):
        raise AssertionError("Unexpected bootstrap state")
    if setup:
        api.post(
            "/api/0/auth/bootstrap/", json=credentials, headers={"Origin": ORIGIN}
        ).raise_for_status()
        if api.get("/api/0/auth/options/").raise_for_status().json()["setup"]:
            raise AssertionError("Bootstrap remained enabled")
    login = api.post("/api/0/auth/login/", json=credentials).raise_for_status().json()
    api.headers["Authorization"] = "Bearer " + login["token"]
    if not api.get("/api/0/auth/me/").raise_for_status().json()["is_superuser"]:
        raise AssertionError("Lost administrator privileges")

    if stage == "first":
        api.post("/api/0/organizations/", json={"name": "Demo", "slug": "demo"}).raise_for_status()
        api.post(
            "/api/0/organizations/demo/projects/", json={"name": "App", "slug": "app"}
        ).raise_for_status()
        api.put(PROJECT, json={"retention_days": 42}).raise_for_status()
    else:
        check_event(api, BEFORE)

    project = api.get(PROJECT).raise_for_status().json()
    if project["retention_days"] != 42:
        raise AssertionError("Lost project retention setting")
    (key,) = api.get(PROJECT + "keys/").raise_for_status().json()
    event_id = EVENT_IDS[stage]
    envelope = b"\n".join(
        [
            orjson.dumps({"event_id": event_id}),
            b'{"type":"event"}',
            orjson.dumps({"event_id": event_id, "message": f"probe-{event_id}"}),
            b'{"type":"attachment","filename":"probe.txt","length":32}',
            event_id.encode(),
        ]
    )
    httpx.post(
        f"{ORIGIN}/api/{project['id']}/envelope/",
        params={"sentry_key": key["public"]},
        content=envelope,
        trust_env=False,
    ).raise_for_status()
    check_event(api, event_id)


if __name__ == "__main__":
    with httpx.Client(base_url=ORIGIN, trust_env=False, timeout=10) as client:
        probe(client, sys.argv[1], sys.argv[2])
