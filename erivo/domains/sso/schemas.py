from typing import Annotated, Literal

from pydantic import BaseModel, Field

Protocol = Literal["oidc", "saml"]
OpaqueCode = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]
BindingId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Options(BaseModel):
    oidc: bool
    saml: bool


class StartOut(BaseModel):
    url: str


class ExchangeIn(BaseModel):
    code: OpaqueCode
    otp: Annotated[str, Field(pattern=r"^[0-9]{6}$")] | None = None


class BindingIn(BaseModel):
    protocol: Protocol
    subject: str = Field(min_length=1, max_length=255)
    user_id: int = Field(gt=0, le=2**63 - 1)


class BindingOut(BindingIn):
    id: BindingId
    organization_id: int
    issuer: str
    approved: bool


class BrowserFlow(BaseModel):
    protocol: Protocol
    issuer: str
    challenge: str  # OIDC nonce or SAML AuthnRequest ID
    verifier: str = ""  # OIDC PKCE verifier


class Handoff(BaseModel):
    binding_id: str
    user_id: int
    password_digest: str
