#!/usr/bin/env python3
"""Exercise Erivo's real API and pipeline processes on a disposable Pro stack."""

import argparse
import asyncio
import math
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

import asyncpg
import docker
import httpx
import psutil
from redis.asyncio import Redis
from sentry_sdk import Client
from sentry_sdk.envelope import Envelope

from erivo.domains.ingest.buffer import DEAD, GROUP, STREAM

ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = "127.0.0.1"
PG_IMAGE = "postgres:17-alpine"
VALKEY_IMAGE = "valkey/valkey:8-alpine"
SAMPLE_LIMIT = 2


def require(condition: object, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


async def wait_for[T](label: str, probe: Callable[[], Awaitable[T]], deadline_s: float = 30) -> T:
    try:
        async with asyncio.timeout(deadline_s):
            while not (result := await probe()):  # noqa: ASYNC110 (external state)
                await asyncio.sleep(0.05)
            return result
    except TimeoutError as exc:
        raise RuntimeError(f"Timed out after {deadline_s:g}s: {label}") from exc


def local_api_url() -> str:
    with socket.socket() as sock:
        sock.bind((LOOPBACK, 0))
        return f"http://{LOOPBACK}:{sock.getsockname()[1]}"


def stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)


@dataclass(frozen=True)
class Project:
    id: int
    key: str

    def dsn(self, api: str) -> str:
        return f"http://{self.key}@{api.removeprefix('http://')}/{self.id}"


@dataclass(frozen=True)
class Sample:
    project: Project
    group: str
    id: UUID

    def event(self) -> dict:
        return {
            "event_id": self.id.hex,
            "platform": "python",
            "level": "error",
            "message": "Scale check error",
            "fingerprint": [self.group],
            "tags": {"scale_case": self.id.hex, "scale_group": self.group},
        }


def send_sdk(api: str, sample: Sample) -> None:
    # The default SDK transport makes a real HTTP request; DB verification catches drops.
    client = Client(
        dsn=sample.project.dsn(api),
        auto_session_tracking=False,
        default_integrations=False,
        http_proxy="",
        https_proxy="",
        send_client_reports=False,
    )
    try:
        require(client.capture_event(sample.event()) == sample.id.hex, "SDK did not queue event")
    finally:
        client.close(timeout=10)


def response_json(response: httpx.Response, status: int):
    require(
        response.status_code == status,
        f"{response.request.method} {response.request.url.path}: "
        f"expected {status}, got {response.status_code}: {response.text[:400]}",
    )
    if response.content:
        return response.json()
    return None


async def setup(http: httpx.AsyncClient, api: str) -> tuple[list[Project], dict[str, str]]:
    account = {"email": "scale@example.test", "password": uuid4().hex}
    response_json(
        await http.post(f"{api}/api/0/auth/register/", json=account),
        201,
    )
    login = response_json(await http.post(f"{api}/api/0/auth/login/", json=account), 200)
    headers = {"Authorization": f"Bearer {login['token']}"}
    org = f"{api}/api/0/organizations/"
    response_json(
        await http.post(org, json={"name": "Scale", "slug": "scale"}, headers=headers), 201
    )
    projects = []
    for slug in ("one", "two"):
        project = response_json(
            await http.post(
                f"{org}scale/projects/", json={"name": slug, "slug": slug}, headers=headers
            ),
            201,
        )
        keys = response_json(
            await http.get(f"{api}/api/0/projects/scale/{slug}/keys/", headers=headers), 200
        )
        projects.append(Project(int(project["id"]), keys[0]["public"]))
    return projects, headers


async def verify(
    db: asyncpg.Connection, samples: list[Sample]
) -> tuple[dict[UUID, int], set[UUID]]:
    expected = {sample.id: sample for sample in samples}
    receipts = await db.fetch("SELECT event_id, project_id FROM event_receipts")
    require(
        len(receipts) == len(samples)
        and {row["event_id"]: row["project_id"] for row in receipts}
        == {sample.id: sample.project.id for sample in samples},
        f"Receipt mismatch: {len(receipts)} rows for {len(samples)} events",
    )
    rows = await db.fetch("""
        SELECT event_id, project_id, issue_id,
               tags->>'scale_case' AS tag, tags->>'scale_group' AS group_tag
        FROM issue_occurrences
    """)
    occurrences = {row["event_id"]: row for row in rows}
    require(
        len(rows) == len(samples) and occurrences.keys() == expected.keys(),
        "Occurrence IDs differ from accepted events",
    )
    groups: dict[tuple[int, str], int] = {}
    counts: Counter[int] = Counter()
    for event_id, row in occurrences.items():
        sample = expected[event_id]
        key = (sample.project.id, sample.group)
        issue = row["issue_id"]
        require(
            (row["tag"], row["group_tag"]) == (event_id.hex, sample.group),
            f"Wrong tags for {event_id}",
        )
        require(row["project_id"] == key[0], f"Wrong occurrence project for {event_id}")
        require(groups.setdefault(key, issue) == issue, f"Group {key} split across issues")
        counts[issue] += 1
    require(len(set(groups.values())) == len(groups), "Distinct project/group pairs merged")
    for label, query in (
        ("Issue", "SELECT id, times_seen FROM issues"),
        ("Hourly bucket", "SELECT issue_id, sum(count) FROM issue_stat_buckets GROUP BY issue_id"),
    ):
        require(dict(await db.fetch(query)) == counts, f"{label} counts do not match occurrences")
    require(
        dict(await db.fetch("SELECT id, project_id FROM issues"))
        == {issue: project for (project, _), issue in groups.items()},
        "Issue project mismatch",
    )
    payloads = await db.fetch("""
        SELECT event_id, issue_id, project_id, date_trunc('hour', received_at) AS hour FROM events
    """)
    saved = {row["event_id"] for row in payloads}
    require(len(saved) == len(payloads) and saved <= expected.keys(), "Unexpected stored payloads")
    for row in payloads:
        occurrence = occurrences[row["event_id"]]
        require(
            (row["project_id"], row["issue_id"])
            == (occurrence["project_id"], occurrence["issue_id"]),
            "Payload points to wrong project or issue",
        )
    per_hour = Counter((row["issue_id"], row["hour"]) for row in payloads)
    require(max(per_hour.values(), default=0) <= SAMPLE_LIMIT, "Sampling limit exceeded")
    require({issue for issue, _ in per_hour} == counts.keys(), "Issue has no sampled payload")
    return {event_id: row["issue_id"] for event_id, row in occurrences.items()}, saved


async def exercise(
    stack: ExitStack, directory: Path, database_url: str, redis_url: str, args: argparse.Namespace
) -> None:
    apis = [local_api_url() for _ in range(2)]
    while apis[0] == apis[1]:
        apis[1] = local_api_url()
    env = {
        "PATH": os.defpath,
        "PYTHONPATH": str(ROOT),
        "PYTHONUNBUFFERED": "1",
        "DATABASE_URL": database_url,
        "VALKEY_URL": redis_url,
        "HOST": LOOPBACK,
        "ENABLE_USER_REGISTRATION": "true",
        "PUBLIC_URL": apis[0],
        "SECRET_KEY": uuid4().hex,
        "FILE_STORAGE_PATH": str(directory / "files"),
        "STORE_PER_ISSUE_HOURLY": str(SAMPLE_LIMIT),
        "PIPELINE_BATCH_SIZE": "128",
    }

    def launch(
        name: str, role: str, api: str = "", command: str = "run"
    ) -> subprocess.Popen[bytes]:
        home = directory / name
        home.mkdir()
        cmd = [sys.executable, "-m", "erivo", command]
        if args.app_cpus and command == "run":
            cmd = ["taskset", "--cpu-list", ",".join(map(str, args.app_cpus)), *cmd]
        with (directory / f"{name}.log").open("wb") as log:
            process = subprocess.Popen(
                cmd,
                cwd=directory,
                env=env
                | {
                    "HOME": str(home),
                    "SERVER_ROLE": role,
                    "PORT": api.rsplit(":", 1)[-1] or "8000",
                },
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        stack.callback(stop, process)
        return process

    # The CLI resolves Alembic files relative to cwd. The temporary cwd also isolates .env.
    for name in ("alembic.ini", "migrations"):
        (directory / name).symlink_to(ROOT / name)
    migration = launch("migrate", "api", command="migrate")
    require(await asyncio.to_thread(migration.wait, 60) == 0, "Migration failed")
    api_processes = [launch(f"api-{i}", "api", api) for i, api in enumerate(apis)]
    workers = {name: launch(name, "worker") for name in ("worker-0", "worker-1")}

    def report_memory(label: str) -> None:
        roles = {f"api-{i}": process for i, process in enumerate(api_processes)} | workers
        for name, process in roles.items():
            if process.poll() is not None:
                continue
            parent = psutil.Process(process.pid)
            tree = [parent, *parent.children(recursive=True)]
            if args.app_cpus:
                for member in tree:
                    require(set(member.cpu_affinity()) == set(args.app_cpus), f"{name} affinity")
            rss = [round(member.memory_info().rss / 1024**2, 1) for member in tree]
            print(f"{label} {name} RSS MiB (parent, children): {rss}")

    async def worker_ready(name: str) -> bool:
        require(workers[name].poll() is None, f"{name} exited")
        return (directory / name / ".erivo-heartbeat").exists()

    async with (
        httpx.AsyncClient(trust_env=False, timeout=15) as http,
        Redis.from_url(redis_url) as redis,
        asyncpg.create_pool(database_url.replace("+asyncpg", ""), min_size=1, max_size=1) as pool,
        pool.acquire() as db,
    ):

        async def api_ready(index: int) -> bool:
            require(api_processes[index].poll() is None, f"API {index} exited")
            try:
                return (await http.get(f"{apis[index]}/health/ready")).status_code == 200
            except httpx.ConnectError:
                return False

        for i in range(len(apis)):
            await wait_for(f"API {i} readiness", lambda i=i: api_ready(i))
        for name in workers:
            await wait_for(f"{name} heartbeat", lambda name=name: worker_ready(name))
        server = await redis.info("server")
        print(
            f"PostgreSQL {await db.fetchval('SHOW server_version')}, "
            f"Valkey {server.get('valkey_version', server['redis_version'])}, "
            f"application CPUs: {args.app_cpus or 'inherited'}"
        )
        report_memory("ready")
        projects, headers = await setup(http, apis[0])
        traffic = asyncio.Semaphore(args.concurrency)

        async def send(sample: Sample, api: str) -> tuple[float, float]:
            envelope = Envelope(headers={"event_id": sample.id.hex, "dsn": sample.project.dsn(api)})
            envelope.add_event(sample.event())
            async with traffic:
                start = time.monotonic()
                response = await http.post(
                    f"{api}/api/{sample.project.id}/envelope/",
                    content=envelope.serialize(),
                    headers={"Content-Type": "application/x-sentry-envelope"},
                )
                elapsed = time.monotonic() - start
            require(response_json(response, 200)["id"] == sample.id.hex, "Ingest ID mismatch")
            return start, elapsed

        async def drain() -> bool:
            require(await redis.xlen(DEAD) == 0, "Pipeline produced dead letters")
            return (
                await redis.xlen(STREAM) == 0
                and not (await redis.xpending(STREAM, GROUP))["pending"]
            )

        def samples(count: int, distinct: int, prefix: str) -> list[Sample]:
            return [
                Sample(projects[i % 2], f"{prefix}-{i % distinct}", uuid4()) for i in range(count)
            ]

        async def burst(events: list[Sample], label: str) -> None:
            async def visible() -> bool:
                found = response_json(
                    await http.get(
                        f"{apis[0]}/api/0/organizations/scale/issues/",
                        headers=headers,
                        params={"query": f"scale_case:{events[-1].id.hex}"},
                    ),
                    200,
                )
                return len(found) == 1

            async def observed(probe: Callable[[], Awaitable[bool]]) -> float:
                await wait_for(f"{label} {probe.__name__}", probe, deadline_s=90)
                return time.monotonic()

            started = time.monotonic()
            times = await asyncio.gather(
                *(send(event, apis[i % 2]) for i, event in enumerate(events))
            )
            accepted = time.monotonic()
            backlog = await redis.xlen(STREAM)
            in_flight = (await redis.xpending(STREAM, GROUP))["pending"]
            done, seen = await asyncio.gather(observed(drain), observed(visible))
            latencies = sorted(elapsed * 1000 for _, elapsed in times)
            p95_ms = latencies[math.ceil(len(times) * 0.95) - 1]
            p99_ms = latencies[math.ceil(len(times) * 0.99) - 1]
            print(
                f"{label}: {len(events)} HTTP 200; ingest={len(events) / (accepted - started):.0f} "
                f"req/s, HTTP p95={p95_ms:.1f} ms, p99={p99_ms:.1f} ms; "
                f"after send: backlog={backlog}, pending={in_flight}; "
                f"send+drain={done - started:.3f}s "
                f"({len(events) / (done - started):.0f} events/s); "
                f"last sample POST to search result={seen - times[-1][0]:.3f}s"
            )
            report_memory("drained")

        # Hold the writer lock so both workers have observable pending entries and no ACK races.
        async def lock_projects() -> None:
            await db.fetch("SELECT id FROM projects ORDER BY id FOR UPDATE")

        async def pending() -> dict[bytes, int]:
            info = await redis.xpending(STREAM, GROUP)
            return {row["name"]: row["pending"] for row in info["consumers"]}

        async def both_pending() -> bool:
            return len(await pending()) == 2

        duplicate_probe = samples(24, 1, "cross-api")
        async with db.transaction():
            await lock_projects()
            # Start with one event: it's either already claimed or will be taken independently
            # before the remaining burst (the owner is stuck acquiring the writer lock).
            await send(duplicate_probe[0], apis[0])
            await wait_for("first worker delivery", pending)
            await asyncio.gather(*(send(event, api) for event in duplicate_probe for api in apis))

            await wait_for("both workers hold pending deliveries", both_pending)
            staged = await redis.xrange(STREAM)
            require(len(staged) == len(duplicate_probe), "Cross-API dedup queued extra entries")
        await wait_for("dual-worker probe drain", drain)
        sdk_events = samples(2, 2, "sdk")
        await asyncio.gather(
            *(
                asyncio.to_thread(send_sdk, api, event)
                for api, event in zip(apis, sdk_events, strict=True)
            )
        )
        await wait_for("SDK drain", drain)
        _, saved = await verify(db, duplicate_probe + sdk_events)
        sampled_out = next((event for event in duplicate_probe if event.id not in saved), None)
        if sampled_out is None:
            raise RuntimeError("Sampling probe retained every payload")
        replay_fields = next(
            fields for _, fields in staged if fields[b"eid"] == sampled_out.id.hex.encode()
        )
        print(
            f"Dual worker probe: both claimed entries; {len(staged)} queued "
            "for 49 HTTP sends; 2 SDK events"
        )

        baseline = samples(args.events, args.groups, "baseline")
        await burst(baseline, "2 API / 2 workers")

        crash = Sample(projects[0], "crash", uuid4())
        async with db.transaction():
            await lock_projects()
            await send(crash, apis[1])
            owners = await wait_for("crash probe pending", pending)
            require(sum(owners.values()) == 1, f"Unexpected pending deliveries: {owners}")
            owner_pid = int(next(iter(owners)).rsplit(b"-", 2)[1])
            victim, process = next((name, p) for name, p in workers.items() if p.pid == owner_pid)
            process.kill()
            require(
                await asyncio.to_thread(process.wait, 5) == -signal.SIGKILL, "Worker did not die"
            )
            require(
                not await db.fetchval("SELECT 1 FROM event_receipts WHERE event_id=$1", crash.id),
                "Crash probe committed before crash",
            )
            killed_at = time.monotonic()
            print(f"Killed {victim} (PID {process.pid}) with one uncommitted pending event")

        async def survivor_drained() -> bool:
            require(await redis.xlen(DEAD) == 0, "Pipeline produced dead letters")
            return await redis.xlen(STREAM) <= 1

        degraded = samples(args.events // 4, args.groups, "degraded")
        started = time.monotonic()
        await asyncio.gather(*(send(event, apis[i % 2]) for i, event in enumerate(degraded)))
        await wait_for("survivor handles new traffic", survivor_drained, deadline_s=45)
        require(await pending() == owners, "Original pending delivery disappeared before reclaim")
        require(
            await db.fetchval(
                "SELECT count(*) FROM event_receipts WHERE event_id = ANY($1::uuid[])",
                [event.id for event in degraded],
            )
            == len(degraded),
            "Survivor did not commit all new events before recovery",
        )
        print(
            f"2 API / 1 worker: {len(degraded)} new events committed "
            f"in {time.monotonic() - started:.3f}s"
        )
        await wait_for("survivor reclaims killed worker's pending event", drain, deadline_s=110)
        require(
            await db.fetchval("SELECT 1 FROM event_receipts WHERE event_id=$1", crash.id),
            "Reclaimed event is missing",
        )
        print(
            "Pending event reclaimed and committed "
            f"{time.monotonic() - killed_at:.3f}s after SIGKILL"
        )

        workers["worker-replacement"] = launch("worker-replacement", "worker")
        await wait_for("replacement heartbeat", lambda: worker_ready("worker-replacement"))
        # Replay the exact sampled-out entry after commit, bypassing ONLY ingress TTL dedup.
        # Put the fresh event first: the replay still takes the same project writer lock.
        restore_probe = Sample(projects[0], "replacement", uuid4())
        async with db.transaction():
            await lock_projects()
            await send(restore_probe, apis[0])
            await wait_for("first restored worker delivery", pending)
            await redis.xadd(STREAM, replay_fields)
            await wait_for("survivor and replacement both consume", both_pending)
        await wait_for("replacement probe drain", drain)
        restored = samples(args.events // 4, args.groups, "restored")
        await burst(restored, "2 API / 2 workers restored")
        all_events = duplicate_probe + sdk_events + baseline + [crash, restore_probe] + degraded
        all_events += restored
        issues, final_saved = await verify(db, all_events)
        require(sampled_out.id not in final_saved, "Replayed sampled-out event gained a payload")
        for api in apis:
            found = response_json(
                await http.get(
                    f"{api}/api/0/organizations/scale/issues/",
                    headers=headers,
                    params={"query": f"scale_case:{sampled_out.id.hex}"},
                ),
                200,
            )
            require(
                [(int(issue["id"]), int(issue["count"])) for issue in found]
                == [(issues[sampled_out.id], 12)],
                f"Wrong search result/counter on {api}",
            )
        print(
            f"PASS: {len(all_events)} unique events/receipts/occurrences/tags, "
            f"{len(set(issues.values()))} issues, {len(final_saved)} sampled payloads; "
            "exact issue/bucket counts; no pending, backlog or dead letters"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--app-cpus", type=int, nargs="+", help="Linux CPU IDs shared by API and worker processes"
    )
    parser.add_argument("--events", type=int, default=4096, help="Baseline events (default: 4096)")
    parser.add_argument("--groups", type=int, default=1024, help="Baseline groups (default: 1024)")
    parser.add_argument(
        "--concurrency", type=int, default=64, help="In-flight HTTP sends (default: 64)"
    )
    args = parser.parse_args()
    if args.app_cpus and not set(args.app_cpus) <= os.sched_getaffinity(0):
        parser.error("Choose application CPUs within the current affinity mask")
    if not 64 <= args.events <= 20000 or not 2 <= args.groups <= args.events:
        parser.error("Require 64 <= events <= 20000 and 2 <= groups <= events")
    if not 2 <= args.concurrency <= 100:
        parser.error("Require 2 <= concurrency <= 100")

    # Ignore ambient Docker remotes, auth and testcontainers overrides. Use cached images only.
    for key in list(os.environ):
        if key.startswith(("DOCKER_", "TESTCONTAINERS_")):
            del os.environ[key]
    os.environ.update(
        DOCKER_HOST="unix:///var/run/docker.sock",
        TESTCONTAINERS_HOST_OVERRIDE=LOOPBACK,
        TESTCONTAINERS_RYUK_DISABLED="true",
    )
    from testcontainers.community.postgres import PostgresContainer
    from testcontainers.community.redis import RedisContainer

    with closing(docker.from_env()) as client:
        try:
            images = [client.images.get(image).id for image in (PG_IMAGE, VALKEY_IMAGE)]
        except docker.errors.ImageNotFound as exc:
            raise RuntimeError(
                f"Cache {PG_IMAGE} and {VALKEY_IMAGE} locally before running"
            ) from exc

    with tempfile.TemporaryDirectory(prefix="erivo-scale-") as temp:
        directory = Path(temp)
        try:
            with ExitStack() as stack:
                pg = PostgresContainer(images[0], driver="asyncpg", password=uuid4().hex)
                redis = RedisContainer(images[1])
                for container, port in ((pg, 5432), (redis, 6379)):
                    # Testcontainers' helper accepts only a port; Docker also supports (host, port).
                    cast("dict[str, tuple[str, int]]", container.ports)[str(port)] = (LOOPBACK, 0)
                    stack.enter_context(container)
                asyncio.run(
                    exercise(
                        stack,
                        directory,
                        pg.get_connection_url(host=LOOPBACK),
                        f"redis://{LOOPBACK}:{redis.get_exposed_port(6379)}/0",
                        args,
                    )
                )
        except BaseException:
            for log in sorted(directory.glob("*.log")):
                lines = log.read_text(errors="replace").splitlines()
                print(f"--- {log.name} (tail) ---\n" + "\n".join(lines[-8:]), file=sys.stderr)
            raise


if __name__ == "__main__":
    main()
