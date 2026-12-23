# Your first error

Run Erivo on your computer, send one Python exception and find the line that raised it. You need Docker and a Python environment on the same machine.

Already running Erivo? [Connect an SDK](platforms.md) or [investigate an issue](features.md). For a public service, use the [production guide](production.md).

## Start Lite

```bash
docker run -d --name erivo \
  --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  -v erivo-data:/data \
  ghcr.io/yaroslavlky/erivo:latest
```

Open [localhost:8000](http://localhost:8000). If Docker reports a name conflict, see [reusing a container](installation.md#lite).

1. Create the first administrator account. Keep the port bound to localhost during setup.
2. Create an organization, then open **Projects** and create a project for your application.
3. Choose **Connect SDK** and copy the full DSN. This address tells the SDK which server, project and public key to use.

## Send an exception

In a virtual environment, replace the example DSN with the value you copied. Keep the project number at the end.

```bash
python -m pip install sentry-sdk
export SENTRY_DSN='http://PUBLIC_KEY@localhost:8000/1'
```

Run this script in the same shell. It catches an error on purpose. The final line gives the SDK time to send it before Python exits.

```bash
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

Open **Issues**, select your project and search for `Order total`. Open the matching row. Check for `ValueError`, environment `test` and release `shop@1`. Run the script again and refresh. The same issue should now have two events.

The ID printed by Python identifies an event on the client. If the issue never appears, [check delivery](troubleshooting.md#missing-events).

## Where to go next

- [Read a stack trace and verify a fix](features.md) with the issue you just created.
- [Keep your local data](installation.md) between runs. Lite keeps pending events in memory.
- [Choose a deployment](comparisons.md) before connecting a team.
