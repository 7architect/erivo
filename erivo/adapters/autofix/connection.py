"""Keep operator credentials in a dedicated TLS client, separate from Job management."""

import asyncio
import ssl
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx

from erivo.adapters.autofix.identity import verify_service_account
from erivo.adapters.autofix.kubeconfig import Credentials
from erivo.domains.autofix.runtime import ExecutionError


@asynccontextmanager
async def connection(
    credentials: Credentials, expected: str | None = None
) -> AsyncGenerator[tuple[httpx.AsyncClient, str]]:
    try:
        context = await asyncio.to_thread(
            ssl.create_default_context, cadata=credentials.ca_pem or None
        )
        token = credentials.token.get_secret_value()
        async with httpx.AsyncClient(
            base_url=credentials.server,
            verify=context,
            headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
            timeout=10,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            name = await verify_service_account(client, token)
            if expected is not None and name != expected:
                raise ExecutionError("service_account_required")
            yield client, name
    except (ssl.SSLError, httpx.HTTPError, httpx.InvalidURL):
        raise ExecutionError("kubernetes_unavailable", retryable=True) from None
