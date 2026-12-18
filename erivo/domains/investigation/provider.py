import asyncio
from typing import Any

import httpx
import orjson
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from erivo.domains.investigation.schemas import InvestigationReport, Recommendation

MAX_RESPONSE_BYTES = 16_384
SYSTEM_PROMPT = (
    "Prioritize the supplied diagnostic actions for this issue. Return only JSON "
    'of the form {"priorities":["action_code"]}. Choose at most 3 listed actions. '
    "No text or other keys. A release change does not by itself prove a regression."
)


class _ProviderResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    priorities: list[Recommendation] = Field(min_length=1, max_length=3)


class InvestigationProvider:
    def __init__(self, http: httpx.AsyncClient, base_url: str, api_key: str, model: str) -> None:
        self._http = http
        self._base_url = base_url.strip()
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._slots = asyncio.Semaphore(2)

    async def prioritize(self, report: InvestigationReport) -> None:
        if not (self._base_url and self._api_key and self._model):
            return
        report.provider_status = "unavailable"
        if self._slots.locked():
            return
        async with self._slots:
            priorities = await self._request(report)
        if priorities is not None:
            report.provider_status = "completed"
            report.provider_priorities = priorities

    async def _request(self, report: InvestigationReport) -> list[Recommendation] | None:
        # Build a separate, closed egress projection. No values originating in SDK strings,
        # no IDs, no timestamps, no user/release/host/frame names, no tools or user prompts.
        facts = {
            "occurrences": min(report.times_seen, 10_000),
            "saved_examples": len(report.events),
            "frames": sum(len(event.frames) for event in report.events),
            "app_frames": sum(frame.in_app for event in report.events for frame in event.frames),
            "sampled_environments": len(
                {d.environment for d in report.deployments if d.environment}
            ),
            "multiple_sampled_releases": report.multiple_sampled_releases,
            "observed_regression_signal": report.last_regression_at is not None,
            "actions": report.recommendations,
        }
        try:
            url = httpx.URL(self._base_url)
            if (
                url.scheme not in {"http", "https"}
                or not url.host
                or url.userinfo
                or url.query
                or url.fragment
            ):
                return None
            url = url.copy_with(raw_path=url.raw_path.rstrip(b"/") + b"/chat/completions")
            content = await self._completion(url, facts)
            if content is None:
                return None
            result = _ProviderResult.model_validate_json(content)
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValidationError, ValueError):
            return None
        if len(set(result.priorities)) != len(result.priorities) or any(
            item not in report.recommendations for item in result.priorities
        ):
            return None
        return result.priorities

    async def _completion(self, url: httpx.URL, facts: dict[str, Any]) -> str | None:
        body = {
            "model": self._model,
            "max_tokens": 160,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": orjson.dumps(facts).decode()},
            ],
        }
        async with (
            asyncio.timeout(8),
            self._http.stream(
                "POST",
                url,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Accept-Encoding": "identity",
                },
                json=body,
                follow_redirects=False,
            ) as response,
        ):
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                return None
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                    return None
                data.extend(chunk)
        decoded: Any = orjson.loads(data)
        try:
            message = decoded["choices"][0]["message"]
            content = message["content"]
            if message.get("tool_calls") or message.get("function_call"):
                return None
        except (IndexError, KeyError, TypeError):
            return None
        return content if isinstance(content, str) else None
