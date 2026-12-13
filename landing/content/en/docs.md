# Your first error

Run Erivo locally, connect an application and check that the error reaches your inbox. For a public server, start with the [production guide](production/).

## Start Lite

With Docker installed, run the command below on a trusted local machine. The first visitor creates the administrator account. Keep the port bound to loopback.

```bash
docker run -d --name erivo --restart unless-stopped -p 127.0.0.1:8000:8000 -v erivo-data:/data ghcr.io/yaroslavlky/erivo:latest
```

Open `http://localhost:8000`, create the administrator account, then create an organization. In **Projects**, create a Python project and copy its public DSN. You can retrieve it later from the project's key settings.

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

> Lite keeps its queue in memory. Restarting it can discard pending events. Stop with `docker stop erivo`. Start again with `docker start erivo`.
