from typing import Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr


class ExecutionSpec(BaseModel):
    """One immutable execution attempt. The gateway credential is never persisted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    execution_id: UUID
    run_id: int = Field(gt=0)
    attempt: int = Field(ge=1)
    phase: Literal["agent", "checks"]
    profile: str = Field(min_length=1, max_length=100)
    deadline: AwareDatetime
    token: SecretStr = Field(exclude=True, repr=False, min_length=1)
    input_sha256: str = Field(default="", pattern="^([0-9a-f]{64})?$")


class ExecutionRef(BaseModel):
    """Opaque to the orchestrator. Store the entire reference between observations."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    backend: str
    target: str
    external_id: str


class ExecutionStatus(BaseModel):
    state: Literal["pending", "running", "succeeded", "failed", "cancelled", "missing"]
    reason: str = ""
    retryable: bool = False


class ExecutionError(Exception):
    def __init__(self, reason: str, *, retryable: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


class ExecutionBackend(Protocol):
    async def ensure(self, spec: ExecutionSpec) -> ExecutionRef: ...
    async def inspect(self, ref: ExecutionRef) -> ExecutionStatus: ...
    async def cancel(self, ref: ExecutionRef) -> None: ...
    async def cleanup(self, ref: ExecutionRef) -> None: ...
