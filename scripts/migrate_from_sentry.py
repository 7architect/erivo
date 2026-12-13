import argparse
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

Row = dict[str, Any]
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def client(origin: str, secret: str) -> httpx.Client:
    url = httpx.URL(origin)
    local = url.host in {"localhost", "127.0.0.1", "::1"}
    if (
        not url.host
        or url.userinfo
        or url.query
        or url.fragment
        or url.path != "/"
        or not (url.scheme == "https" or (local and url.scheme == "http"))
    ):
        raise ValueError(
            "Supply an HTTPS origin without path or credentials (HTTP on loopback only)"
        )
    if not secret:
        raise ValueError("Missing API token")
    return httpx.Client(
        base_url=url.join("/api/0/"),
        headers={"Authorization": f"Bearer {secret}"},
        timeout=30,
    )


def pages(api: httpx.Client, path: str) -> Iterator[Row]:
    url = api.base_url.join(path)
    seen = set()
    while url not in seen:
        seen.add(url)
        response = api.get(url).raise_for_status()
        items = response.json()
        if not isinstance(items, list):
            raise ValueError("Expected a list in the source API response")
        yield from items
        link = response.links.get("next")
        if not link or link.get("results") == "false":
            return
        next_url = url.join(link["url"])
        if next_url.copy_with(query=None) != url.copy_with(query=None):
            raise ValueError("Source pagination changed endpoint")
        url = next_url
    raise ValueError("Pagination loop in source API")


def exists(api: httpx.Client, path: str) -> bool:
    response = api.get(path)
    if response.status_code == 404:
        return False
    response.raise_for_status()
    return True


def migrate(
    source: httpx.Client, target: httpx.Client, org: str, *, apply: bool, releases: bool = False
) -> list[Row]:
    if not SLUG.fullmatch(org):
        raise ValueError("Invalid organization slug")
    path = f"organizations/{org}/"
    organization = source.get(path).raise_for_status().json()
    projects = list(pages(source, path + "projects/"))
    report = []
    present = exists(target, path)
    existing = {p["slug"] for p in pages(target, path + "projects/")} if present else set()
    if not present and apply:
        target.post(
            "organizations/", json={"name": organization["name"], "slug": org}
        ).raise_for_status()
    create = "created" if apply else "would create"
    report.append({"organization": org, "result": "existing" if present else create})
    imported = set()
    for project in projects:
        slug = project["slug"]
        if not SLUG.fullmatch(slug) or not 1 <= len(project["name"]) <= 100:
            report.append({"project": slug, "result": "skipped: unsupported name or slug"})
            continue
        if slug not in existing and apply:
            body = {key: project.get(key) for key in ("name", "slug", "platform")}
            target.post(path + "projects/", json=body).raise_for_status()
        imported.add(slug)
        report.append({"project": slug, "result": "existing" if slug in existing else create})
    if releases:
        for release in pages(source, path + "releases/"):
            version = release["version"]
            associated = {project["slug"] for project in release.get("projects") or []}
            if (
                not associated
                or not associated <= imported
                or not 1 <= len(version) <= 200
                or version in (".", "..")
            ):
                result = "skipped: check version or project mapping"
            elif present and exists(target, path + "releases/" + quote(version, safe="") + "/"):
                result = "existing"
            else:
                result = create
                if apply:
                    target.post(
                        path + "releases/",
                        json={
                            "version": version,
                            "projects": sorted(associated),
                            "dateReleased": release.get("dateReleased"),
                            "ref": release.get("ref"),
                        },
                    ).raise_for_status()
            report.append({"release": version, "result": result})
    return report


def export_history(source: httpx.Client, org: str, destination: Path) -> None:
    if not SLUG.fullmatch(org):
        raise ValueError("Invalid organization slug")
    with open(
        destination, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)
    ) as output:
        for issue in pages(source, f"organizations/{org}/issues/?query="):
            identifier = issue["id"]
            if not re.fullmatch("[0-9]+", str(identifier)):
                raise ValueError("Expected numeric issue id")
            output.write(json.dumps({"issue": issue}) + "\n")
            for resource in ("notes", "events"):
                for entry in pages(source, f"issues/{identifier}/{resource}/"):
                    output.write(json.dumps({"issue_id": identifier, resource: entry}) + "\n")
        output.write(json.dumps({"complete": True}) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copy Sentry organization, projects and release metadata. Default is dry run."
    )
    parser.add_argument("--source", default="https://sentry.io")
    parser.add_argument("--target", required=True)
    parser.add_argument("--org", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--releases", action="store_true")
    parser.add_argument(
        "--archive",
        type=Path,
        help="Also export issue, note and event summaries to a new private JSONL file",
    )
    args = parser.parse_args()
    try:
        with (
            client(args.source, os.getenv("SENTRY_AUTH_TOKEN", "")) as source,
            client(args.target, os.getenv("ERIVO_TOKEN", "")) as target,
        ):
            if source.base_url == target.base_url:
                parser.error("Use separate source and target origins")
            if args.archive:
                export_history(source, args.org, args.archive)
            report = migrate(source, target, args.org, apply=args.apply, releases=args.releases)
            print(
                json.dumps(
                    {
                        "operations": report,
                        "manual": [
                            "members and teams",
                            "alerts",
                            "ownership",
                            "project settings",
                            "artifacts",
                            "history",
                        ],
                    },
                    indent=2,
                )
            )
    except (httpx.HTTPError, ValueError, OSError, KeyError) as error:
        parser.exit(1, f"Migration stopped: {error}. Review incomplete output before retrying.\n")


if __name__ == "__main__":
    main()
