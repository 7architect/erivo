from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

BlockReason = Literal["single_fingerprint", "incomplete_history"]


class FingerprintOut(BaseModel):
    fingerprint: str
    revision: UUID | None
    times_seen: int = Field(serialization_alias="timesSeen")
    latest_event_id: str | None = Field(serialization_alias="latestEventId")
    strategies: list[str]


class FingerprintsOut(BaseModel):
    fingerprints: list[FingerprintOut]
    unavailable_reason: BlockReason | None = Field(serialization_alias="unavailableReason")


class UnmergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: str = Field(pattern=r"^[0-9a-f]{32}$")
    revision: UUID


class UnmergeOut(BaseModel):
    issue_id: str = Field(serialization_alias="issueId")
