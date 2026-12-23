import asyncio
from typing import Any, cast

import httpx
import orjson

from erivo.domains.autofix.settings import RuntimeConfig

ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/chat/completions",
}
MAX_RESPONSE = 512 * 1024


async def complete(
    http: httpx.AsyncClient, config: RuntimeConfig, payload: dict[str, Any], remaining: float = 90
) -> dict[str, Any]:
    if config.provider == "compatible":
        if not config.base_url:
            raise ValueError
        url = config.base_url.rstrip("/") + "/chat/completions"
    else:
        url = ENDPOINTS[config.provider]
    headers = {"Authorization": f"Bearer {config.api_key}", "Accept-Encoding": "identity"}
    async with (
        asyncio.timeout(min(remaining, 90)),
        http.stream(
            "POST",
            url,
            headers=headers,
            json={**payload, "model": config.model, "max_tokens": 4096},
            follow_redirects=False,
            timeout=90,
        ) as response,
    ):
        response.raise_for_status()
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise ValueError
        result = bytearray()
        async for chunk in response.aiter_bytes():
            if len(result) + len(chunk) > MAX_RESPONSE:
                raise ValueError
            result.extend(chunk)
    data = orjson.loads(result)
    if not isinstance(data, dict) or "error" in data:
        raise ValueError
    response_data = cast("dict[str, Any]", data)
    if not response_data.get("choices") or config.api_key.encode() in orjson.dumps(response_data):
        raise ValueError
    return response_data
