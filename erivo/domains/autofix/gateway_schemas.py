from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Proposal(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    summary: str = Field(max_length=2000, pattern=r"^[^\x00]*$")
    changes: dict[str, str] = Field(max_length=5)


class Result(Proposal):
    execution_id: str
    base_sha: str = Field(pattern="^[0-9a-f]{40}$")
    verified: bool


class _Text(BaseModel):
    type: Literal["text"]
    text: str


class _Message(BaseModel):
    role: Literal["system", "developer", "user", "assistant", "tool"]
    content: str | list[_Text] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class _Tool(BaseModel):
    type: Literal["function"]
    function: dict[str, Any]


class Completion(BaseModel):
    messages: list[_Message] = Field(min_length=1, max_length=200)
    tools: list[_Tool] = Field(default_factory=list[_Tool], max_length=4)
    stream: bool = Field(default=False, strict=True)
