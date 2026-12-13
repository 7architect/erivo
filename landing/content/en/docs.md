# Your first error

Run Erivo locally, connect an application and check that the error reaches your inbox. For a public server, start with the [production guide](production/).

## Start Lite

Install Git, Docker Engine and Docker Compose v2. These commands start a local service bound to the loopback interface.

```bash
git clone https://github.com/yaroslavlky/erivo.git
cd erivo
docker compose -f compose.lite.yaml up -d --build
curl -fsS http://localhost:8000/health/ready
```

Wait for `{"status":"ok"}`. Open `http://localhost:8000`, register, and create an organization. In **Projects**, create a Python project and copy its public DSN. You can retrieve it later from the project's key settings.

## Send an exception

In a Python virtual environment on the same host, replace the example DSN with the entire value from the UI, including the project number.

```bash
python -m pip install sentry-sdk
export SENTRY_DSN='http://PUBLIC_KEY@localhost:8000/1'
python - <<'PY'
import os
import sentry_sdk

sentry_sdk.init(dsn=os.environ["SENTRY_DSN"], environment="test", release="shop@1")
try:
    raise ValueError("Order total is missing")
except ValueError:
    print(sentry_sdk.capture_exception())
sentry_sdk.flush(timeout=5)
PY
```

## Verify the result

Open **Issues**, select the project and search for `Order total`. Check the stack, release and environment. Repeat the command to confirm that the count increases on the same issue. If nothing arrives, follow [Troubleshooting](troubleshooting/).

> Lite keeps its queue in memory. Restarting it can discard pending events. When testing is complete, run `docker compose -f compose.lite.yaml down`. This keeps the SQLite volume.
