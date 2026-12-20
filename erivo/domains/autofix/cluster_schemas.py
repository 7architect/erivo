from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class KubernetesIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    namespace: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
    kubeconfig: SecretStr = Field(min_length=1, max_length=65536, repr=False)


class KubernetesOut(BaseModel):
    status: Literal["unconfigured", "checking", "ready", "failed"]
    namespace: str = ""
    service_account: str = ""
    reason: str | None = None
    can_manage: bool
