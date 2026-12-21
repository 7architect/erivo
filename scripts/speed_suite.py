import argparse
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "speed-test"
RAW = OUT / "raw"
CHARTS = OUT / "charts"
APP_CONTAINER = os.getenv("ERIVO_BENCH_APP_CONTAINER", "erivo-demo")
POSTGRES_CONTAINER = os.getenv("ERIVO_BENCH_POSTGRES_CONTAINER", "erivo-postgres-1")
VALKEY_CONTAINER = os.getenv("ERIVO_BENCH_VALKEY_CONTAINER", "erivo-valkey-1")


def run(command: list[str]) -> str:
    result = subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout.strip()


def json_tail(output: str) -> Any:
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    raise ValueError(f"no JSON in output: {output[-500:]}")


def login(client: httpx.Client, base: str, email: str, password: str) -> str:
    response = client.post(
        f"{base}/api/0/auth/login/",
        json={"email": email, "password": password},
    )
    response.raise_for_status()
    return response.json()["token"]


def setup_bench_project(client: httpx.Client, base: str, token: str) -> tuple[int, str]:
    headers = {"Authorization": f"Bearer {token}"}
    org = client.post(
        f"{base}/api/0/organizations/",
        headers=headers,
        json={"name": "Speed Test", "slug": "speed"},
    )
    if org.status_code not in (201, 409):
        org.raise_for_status()

    project = client.post(
        f"{base}/api/0/organizations/speed/projects/",
        headers=headers,
        json={"name": "Ingest Bench", "slug": "ingest", "platform": "python"},
    )
    if project.status_code == 201:
        data = project.json()
    elif project.status_code == 409:
        projects = client.get(
            f"{base}/api/0/organizations/speed/projects/",
            headers=headers,
        ).json()
        data = next(item for item in projects if item["slug"] == "ingest")
    else:
        project.raise_for_status()

    keys = client.get(
        f"{base}/api/0/projects/speed/ingest/keys/",
        headers=headers,
    ).json()
    key = next((item for item in keys if item["isActive"]), None)
    if key is None:
        raise RuntimeError("bench project has no active key")
    return int(data["id"]), str(key["public"])


def sample_issue(client: httpx.Client, base: str, token: str) -> tuple[str, str | None]:
    headers = {"Authorization": f"Bearer {token}"}
    issues = client.get(
        f"{base}/api/0/organizations/demo/issues/",
        params={"query": "", "project": "web", "limit": 50},
        headers=headers,
    ).json()
    issue = next((item for item in issues if int(item["count"]) > 1), issues[0])
    events = client.get(
        f"{base}/api/0/organizations/demo/issues/{issue['id']}/events/",
        headers=headers,
    ).json()
    return str(issue["id"]), str(events[0]["eventID"]) if events else None


def wait_for_stream(timeout: float = 90) -> dict[str, int | float]:
    cli = ["docker", "exec", VALKEY_CONTAINER, "valkey-cli", "--raw"]
    started = time.monotonic()
    while True:
        length = int(run([*cli, "XLEN", "ingest:events"]))
        pending = int(run([*cli, "XPENDING", "ingest:events", "pipeline"]).splitlines()[0])
        elapsed = time.monotonic() - started
        if length == pending == 0:
            return {
                "length": length,
                "pending": pending,
                "dead": int(run([*cli, "XLEN", "ingest:dead"])),
                "drain_seconds": elapsed,
            }
        if elapsed >= timeout:
            raise TimeoutError(f"Ingest did not drain: length={length} pending={pending}")
        time.sleep(min(0.5, timeout - elapsed))


def counts() -> dict[str, int]:
    output = run(
        [
            "docker",
            "exec",
            POSTGRES_CONTAINER,
            "psql",
            "-U",
            "erivo",
            "-d",
            "erivo",
            "-tAc",
            "select (select count(*) from events), (select count(*) from issues), "
            "(select count(*) from event_receipts), (select count(*) from projects);",
        ]
    )
    events, issues, receipts, projects = (int(part) for part in output.split("|"))
    return {"events": events, "issues": issues, "receipts": receipts, "projects": projects}


def hardware() -> dict[str, Any]:
    total_memory = 0
    with open("/proc/meminfo", encoding="utf-8") as file:
        for line in file:
            if line.startswith("MemTotal:"):
                total_memory = int(line.split()[1]) * 1024
                break
    postgres, valkey = run(
        ["docker", "inspect", "--format", "{{.Config.Image}}", POSTGRES_CONTAINER, VALKEY_CONTAINER]
    ).splitlines()
    return {
        "platform": platform.platform(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
        "memory_bytes": total_memory,
        "server_role": run(
            [
                "docker",
                "exec",
                APP_CONTAINER,
                "python",
                "-c",
                "import os; print(os.getenv('SERVER_ROLE', 'all'))",
            ]
        ),
        "postgres": postgres,
        "valkey": valkey,
    }


class ResourceSampler:
    def __init__(self) -> None:
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.rows: list[dict[str, Any]] = []
        self.phase = "startup"

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def finish(self) -> list[dict[str, Any]]:
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=5)
        return self.rows

    def _loop(self) -> None:
        started = time.monotonic()
        while not self.stop.wait(1.5):
            try:
                output = run(
                    [
                        "docker",
                        "stats",
                        "--no-stream",
                        "--format",
                        "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}",
                        APP_CONTAINER,
                        POSTGRES_CONTAINER,
                        VALKEY_CONTAINER,
                    ]
                )
            except subprocess.CalledProcessError:
                continue
            for line in output.splitlines():
                name, cpu, memory = line.split("|")
                if name not in (APP_CONTAINER, POSTGRES_CONTAINER, VALKEY_CONTAINER):
                    continue
                self.rows.append(
                    {
                        "t": round(time.monotonic() - started, 2),
                        "phase": self.phase,
                        "name": name,
                        "cpu": float(cpu.rstrip("%") or 0),
                        "memory_mib": parse_memory(memory),
                    }
                )


def parse_memory(value: str) -> float:
    used = value.split("/")[0].strip().lower()
    match = re.search(r"([\d.]+)\s*([kmgt]?i?b)", used)
    if match is None:
        return 0.0
    number = float(match.group(1))
    unit = match.group(2)
    base = 1024 if "i" in unit else 1000
    return number * base ** "bkmgt".index(unit[0]) / 1024**2


def chart_files() -> None:
    CHARTS.mkdir(parents=True, exist_ok=True)
    plt.style.use("dark_background")

    ingest = json.loads((RAW / "ingest.json").read_text())
    concurrency = [item["concurrency"] for item in ingest]
    rps = [item["rps"] for item in ingest]
    accepted = [item["accepted_rps"] for item in ingest]

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.plot(concurrency, rps, marker="o", label="Все запросы")
    ax.plot(concurrency, accepted, marker="s", label="Принято 200 OK")
    ax.set_xlabel("Конкурентные клиенты")
    ax.set_ylabel("RPS")
    ax.set_title("Ingest throughput")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHARTS / "ingest_rps.png", dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 5))
    for key, label in (("p50_ms", "p50"), ("p95_ms", "p95"), ("p99_ms", "p99")):
        ax.plot(concurrency, [item[key] for item in ingest], marker="o", label=label)
    ax.set_xlabel("Конкурентные клиенты")
    ax.set_ylabel("Латентность, мс")
    ax.set_title("Ingest latency")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHARTS / "ingest_latency.png", dpi=150)
    plt.close(fig)

    pipeline = json.loads((RAW / "pipeline.json").read_text())
    batches = [item["batch"] for item in pipeline]
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.plot(batches, [item["eps"] for item in pipeline], marker="o")
    ax.set_xlabel("Размер batch")
    ax.set_ylabel("Событий/сек")
    ax.set_title("Pipeline throughput")
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(CHARTS / "pipeline_eps.png", dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 5))
    for key, label in (("p50_batch_ms", "p50 batch"), ("p99_batch_ms", "p99 batch")):
        ax.plot(batches, [item[key] for item in pipeline], marker="o", label=label)
    ax.set_xlabel("Размер batch")
    ax.set_ylabel("Латентность batch, мс")
    ax.set_title("Pipeline batch latency")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHARTS / "pipeline_latency.png", dpi=150)
    plt.close(fig)

    api = json.loads((RAW / "api.json").read_text())
    names = [item["endpoint"] for item in api]
    fig, ax = plt.subplots(figsize=(10, 5))
    x = range(len(names))
    ax.bar([i - 0.2 for i in x], [item["p50_ms"] for item in api], width=0.4, label="p50")
    ax.bar([i + 0.2 for i in x], [item["p99_ms"] for item in api], width=0.4, label="p99")
    ax.set_xticks(list(x), names, rotation=25, ha="right")
    ax.set_ylabel("Латентность, мс")
    ax.set_title("Management API latency")
    ax.grid(axis="y", alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHARTS / "api_latency.png", dpi=150)
    plt.close(fig)

    resources = json.loads((RAW / "resources.json").read_text())
    for metric, title, unit in (
        ("cpu", "CPU", "%"),
        ("memory_mib", "Память контейнеров", "MiB"),
    ):
        fig, ax = plt.subplots(figsize=(9, 5))
        for name, label in (
            (APP_CONTAINER, "app"),
            (POSTGRES_CONTAINER, "postgres"),
            (VALKEY_CONTAINER, "valkey"),
        ):
            rows = [row for row in resources if row["name"] == name]
            if not rows:
                continue
            ax.plot([row["t"] for row in rows], [row[metric] for row in rows], label=label)
        ax.set_xlabel("Время теста, сек")
        ax.set_ylabel(unit)
        ax.set_title(f"{title} во время теста")
        ax.grid(alpha=0.25)
        ax.legend()
        fig.tight_layout()
        fig.savefig(CHARTS / f"resource_{metric}.png", dpi=150)
        plt.close(fig)


def write_report(meta: dict[str, Any]) -> None:
    ingest = json.loads((RAW / "ingest.json").read_text())
    pipeline = json.loads((RAW / "pipeline.json").read_text())
    api = json.loads((RAW / "api.json").read_text())

    def statuses(row: dict[str, Any]) -> str:
        return ", ".join(f"{code} × {count}" for code, count in sorted(row["status"].items()))

    lines = [
        "# Speed test",
        "",
        "Нагрузочный тест Erivo, PostgreSQL и Valkey в Docker.",
        "",
        "## Стенд",
        "",
        f"- Платформа: `{meta['hardware']['platform']}`",
        f"- На хосте генератора нагрузки `{meta['hardware']['cpu_count']}` логических ядер "
        f"и `{meta['hardware']['memory_bytes'] / 1024**3:.1f}` GiB RAM.",
        f"- Контейнер приложения использует `SERVER_ROLE={meta['hardware']['server_role']}`.",
        f"- Postgres: `{meta['hardware']['postgres']}`, Valkey: `{meta['hardware']['valkey']}`",
        "",
        "## Ingest",
        "",
        "| Клиенты | RPS | 200 RPS | p50, мс | p95, мс | p99, мс | Ответы HTTP |",
        "|---:|---:|---:|---:|---:|---:|---|",
    ]
    for item in ingest:
        lines.append(
            f"| {item['concurrency']} | {item['rps']:.1f} | {item['accepted_rps']:.1f} | "
            f"{item['p50_ms']:.2f} | {item['p95_ms']:.2f} | {item['p99_ms']:.2f} | "
            f"{statuses(item)} |"
        )
    lines.extend(
        [
            "",
            "## Pipeline",
            "",
            "| Batch | EPS | p50 batch, мс | p99 batch, мс |",
            "|---:|---:|---:|---:|",
        ]
    )
    for item in pipeline:
        lines.append(
            f"| {item['batch']} | {item['eps']:.1f} | {item['p50_batch_ms']:.1f} | "
            f"{item['p99_batch_ms']:.1f} |"
        )
    lines.extend(
        [
            "",
            "## API",
            "",
            f"Конкурентность: `{api[0]['concurrency']}`, "
            f"запросов на endpoint: `{api[0]['requests']}`.",
            "",
            "| Endpoint | RPS | p50, мс | p95, мс | p99, мс | Ответы HTTP |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )
    for item in api:
        lines.append(
            f"| `{item['endpoint']}` | {item['rps']:.1f} | {item['p50_ms']:.2f} | "
            f"{item['p95_ms']:.2f} | {item['p99_ms']:.2f} | {statuses(item)} |"
        )
    best_ingest = max(ingest, key=lambda item: item["accepted_rps"])
    best_pipeline = max(pipeline, key=lambda item: item["eps"])
    api_p99 = [item["p99_ms"] for item in api]
    stream = meta["stream_after_ingest"]
    lines.extend(
        [
            "",
            "## Вывод",
            "",
            f"- Пик приёма по HTTP 200 составил **{best_ingest['accepted_rps']:.0f} RPS** при "
            f"конкурентности {best_ingest['concurrency']}. "
            f"p99 всех ответов в этом прогоне составил **{best_ingest['p99_ms']:.1f} мс**.",
            f"- После завершения отправки очередь опустела за {stream['drain_seconds']:.2f} с.",
            f"- Прямой вызов `persist_batch` дал до **{best_pipeline['eps']:.0f} EPS** при batch "
            f"{best_pipeline['batch']}.",
            f"- Диапазон p99 по методам API составил {min(api_p99):.1f}–{max(api_p99):.1f} мс.",
            "",
            "## Ограничения",
            "",
            "- HTTP 200 подтверждает запись в буфер. Процентили включают все ответы.",
            "- Замер pipeline обходит очередь и измеряет задержку обработки целого пакета.",
            "- Время опустошения очереди включает интервал опроса и вызовы Docker.",
            "- Результаты зависят от CPU, диска, Docker и фоновых процессов.",
            "",
            "Графики: `charts/`, сырые результаты: `raw/`.",
            "",
        ]
    )
    (OUT / "README.md").write_text("\n".join(lines), encoding="utf-8")
    (OUT / "summary.json").write_text(
        json.dumps(
            {"meta": meta, "ingest": ingest, "pipeline": pipeline, "api": api},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8010")
    parser.add_argument("--n", type=int, default=3000)
    args = parser.parse_args()
    base = args.url.rstrip("/")
    OUT.mkdir(parents=True, exist_ok=True)
    RAW.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(parents=True, exist_ok=True)

    with httpx.Client(timeout=30) as client:
        token = login(client, base, "demo@erivo.local", "demo-password")
        project_id, key = setup_bench_project(client, base, token)
        issue_id, event_id = sample_issue(client, base, token)

    meta = {
        "started_at": datetime.now(UTC).isoformat(),
        "hardware": hardware(),
        "bench_project_id": project_id,
        "counts_before": counts(),
        "stream_before": wait_for_stream(1),
    }
    (RAW / "meta-before.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    sampler = ResourceSampler()
    sampler.start()

    levels = [(1, 500), (5, 1000), (20, 2000), (50, 3000), (100, 3000)]
    ingest: list[dict[str, Any]] = []
    warmup = subprocess.run(
        [
            sys.executable,
            "scripts/bench_ingest.py",
            "--url",
            f"{base}/api/{project_id}/envelope/",
            "--key",
            key,
            "-n",
            "150",
            "--concurrency",
            "5",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    if json_tail(warmup.stdout)["status"] != {"200": 150}:
        raise RuntimeError("Warm-up did not accept all 150 events")
    wait_for_stream()

    sampler.phase = "ingest"
    for concurrency, count in levels:
        print(f"ingest concurrency={concurrency} n={count}", flush=True)
        result = subprocess.run(
            [
                sys.executable,
                "scripts/bench_ingest.py",
                "--url",
                f"{base}/api/{project_id}/envelope/",
                "--key",
                key,
                "-n",
                str(count),
                "--concurrency",
                str(concurrency),
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
        payload = json_tail(result.stdout)
        payload["concurrency"] = concurrency
        ingest.append(payload)
        print(json.dumps(payload, ensure_ascii=False), flush=True)

    (RAW / "ingest.json").write_text(
        json.dumps(ingest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("waiting for stream drain", flush=True)
    stream_after_ingest = wait_for_stream()
    (RAW / "stream-after-ingest.json").write_text(
        json.dumps(stream_after_ingest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if stream_after_ingest["dead"] > meta["stream_before"]["dead"]:
        raise RuntimeError("New dead letters during ingest. See raw/stream-after-ingest.json")

    # Run the benchmark shipped with the application image.
    pipeline: list[dict[str, Any]] = []
    sampler.phase = "pipeline"
    for batch in (50, 250, 500):
        print(f"pipeline batch={batch}", flush=True)
        result = subprocess.run(
            [
                "docker",
                "exec",
                "-w",
                "/app",
                APP_CONTAINER,
                "python",
                "-m",
                "scripts.bench_pipeline",
                "--project",
                str(project_id),
                "-n",
                str(args.n),
                "--batch",
                str(batch),
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
        payload = json_tail(result.stdout)
        payload["batch"] = batch
        pipeline.append(payload)
        print(json.dumps(payload, ensure_ascii=False), flush=True)
    (RAW / "pipeline.json").write_text(
        json.dumps(pipeline, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    sampler.phase = "api"
    api_out = RAW / "api.json"
    api_result = subprocess.run(
        [
            sys.executable,
            "scripts/bench_api.py",
            "--url",
            base,
            "--token",
            token,
            "--org",
            "demo",
            "--issue-id",
            issue_id,
            "--event-id",
            event_id or "",
            "-n",
            str(300),
            "--concurrency",
            "20",
            "--out",
            str(api_out),
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    print(api_result.stdout, flush=True)

    resources = sampler.finish()
    (RAW / "resources.json").write_text(
        json.dumps(resources, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    meta["finished_at"] = datetime.now(UTC).isoformat()
    meta["counts_after"] = counts()
    meta["stream_after"] = wait_for_stream(1)
    meta["stream_after_ingest"] = stream_after_ingest
    (RAW / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    chart_files()
    write_report(meta)
    print(f"speed test written to {OUT}", flush=True)


if __name__ == "__main__":
    main()
