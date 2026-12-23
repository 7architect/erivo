from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

import orjson
from pydantic import JsonValue

from erivo.domains.ingest.buffer import Entry
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.telemetry.models import UserReport


def parse_feedback(entry: Entry, scrubber: Scrubber) -> UserReport | None:
    data: JsonValue = orjson.loads(entry.payload)
    contexts = data.get("contexts") if isinstance(data, dict) else None
    feedback = contexts.get("feedback") if isinstance(contexts, dict) else None
    if not isinstance(feedback, dict):
        raise ValueError("Invalid feedback context")
    associated_id = feedback.get("associated_event_id")
    if associated_id is None:
        return None  # Standalone feedback does not belong to an existing issue.
    if not isinstance(associated_id, str):
        raise ValueError("Invalid associated event ID")
    event_id = UUID(associated_id)

    # Keep only report fields; drop SDK context, user data, URLs and arbitrary payload fields.
    fields: dict[str, str] = {}
    for key in ("name", "contact_email", "message"):
        value = feedback.get(key)
        if isinstance(value, str):
            fields[key] = value.replace("\0", "")
    message = fields.get("message", "")
    if not message.strip():
        raise ValueError("Missing feedback message")
    cleaned: dict[str, JsonValue] = scrubber.scrub({"contexts": {"feedback": fields}})
    contexts = cleaned["contexts"]
    if not isinstance(contexts, dict) or not isinstance(contexts["feedback"], dict):
        return None
    report = contexts["feedback"]
    payload = scrubber.scrub(
        {
            "name": report.get("name"),
            "email": report.get("contact_email"),
            "comments": report["message"],
        }
    )
    payload["name"] = (payload["name"] or "")[:512] or None
    payload["email"] = (payload["email"] or "")[:512] or None
    payload["comments"] = payload["comments"][:8192]
    received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
    return UserReport(
        # UserReport.id is globally unique; SDK IDs are only trusted within their project.
        id=uuid5(NAMESPACE_URL, f"erivo/feedback/{entry.project_id}/{entry.event_id}"),
        project_id=entry.project_id,
        event_id=event_id,
        name=payload["name"],
        email=payload["email"],
        comments=payload["comments"],
        timestamp=received,
        payload=payload,
        received_at=received,
    )
