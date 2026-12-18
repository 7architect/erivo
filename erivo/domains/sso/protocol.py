from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from erivo.api.errors import DomainError


def invalid() -> DomainError:
    return DomainError(401, "sso_invalid", "SSO sign-in is invalid or expired")


def https_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return False
    return (
        not any(ord(ch) <= 32 or ord(ch) == 127 for ch in url)
        and "\\" not in url
        and "#" not in url
        and parts.scheme == "https"
        and bool(parts.hostname)
        and parts.username is None
    )


def with_query(url: str, params: dict[str, str]) -> str:
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    if any(key in params for key, _ in query):
        raise invalid()
    return urlunsplit(parts._replace(query=urlencode([*query, *params.items()])))


def subject_valid(subject: str) -> bool:
    try:
        return (
            0 < len(subject.encode()) <= 255
            and subject == subject.strip()
            and subject.isprintable()
        )
    except UnicodeError:
        return False
