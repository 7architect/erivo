from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=1024)


class TokenInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    scopes: list[str] = Field(default_factory=lambda: ["org:read", "project:read", "event:read"])


class IssuedTokenOut(BaseModel):
    id: int
    name: str
    scopes: list[str]
    token: str


class MeOut(BaseModel):
    id: int
    email: str
    is_superuser: bool
    scopes: list[str]


class TokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    scopes: list[str]
    last_used_at: datetime | None
    expires_at: datetime | None


class Registration(Credentials):
    invitation: str | None = Field(default=None, min_length=16, max_length=128)


class SignIn(Credentials):
    code: str | None = Field(default=None, pattern=r"^[0-9]{6}$")


class AdminSetup(Credentials):
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AccountOptions(BaseModel):
    setup: bool
    registration: bool
    recovery: bool


class RecoveryRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class PasswordReset(BaseModel):
    token: str = Field(min_length=16, max_length=128)
    password: str = Field(min_length=8, max_length=1024)


class Confirmation(BaseModel):
    password: str = Field(min_length=8, max_length=1024)


class FactorConfirmation(Confirmation):
    code: str = Field(pattern=r"^[0-9]{6}$")


class SecurityStatus(BaseModel):
    second_factor: bool
    session_id: int


class FactorSetup(BaseModel):
    secret: str
