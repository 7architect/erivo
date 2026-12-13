import secrets
import time

import pyotp
from pyotp.hotp import HOTP

from erivo.api.errors import DomainError


def new_key() -> str:
    return pyotp.random_base32()


def verified_counter(secret: str, code: str | None) -> int:
    if not code:
        raise DomainError(401, "code_required", "Authenticator code required")
    otp = HOTP(secret)
    current = int(time.time()) // 30
    for counter in (current, current - 1, current + 1):
        if secrets.compare_digest(otp.at(counter), code):
            return counter
    raise invalid_code()


def invalid_code() -> DomainError:
    return DomainError(400, "invalid_code", "Invalid or already used authenticator code")
