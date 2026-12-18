import asyncio
import base64
import hashlib
import json
from datetime import UTC, datetime
from urllib.parse import quote_plus

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from pydantic import BaseModel, ValidationError

from erivo.domains.sso.protocol import https_url, invalid, subject_valid, with_query
from erivo.domains.sso.schemas import BrowserFlow


class Discovery(BaseModel):
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


async def _json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    data: dict[str, str] | None = None,
    auth: httpx.BasicAuth | None = None,
) -> object:
    try:
        async with (
            asyncio.timeout(10),
            client.stream(method, url, data=data, auth=auth, follow_redirects=False) as response,
        ):
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=8192):
                body.extend(chunk)
                if len(body) > 256 * 1024:
                    raise invalid()
            return json.loads(body)
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError, RecursionError):
        raise invalid() from None


async def _discover(client: httpx.AsyncClient, issuer: str) -> Discovery:
    raw = await _json(client, "GET", issuer.rstrip("/") + "/.well-known/openid-configuration")
    try:
        config = Discovery.model_validate(raw)
    except ValidationError:
        raise invalid() from None
    if config.issuer != issuer or not all(
        https_url(url)
        for url in (config.authorization_endpoint, config.token_endpoint, config.jwks_uri)
    ):
        raise invalid()
    return config


async def authorization_url(
    client: httpx.AsyncClient, flow: BrowserFlow, client_id: str, redirect_uri: str, state: str
) -> str:
    config = await _discover(client, flow.issuer)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest())
    return with_query(
        config.authorization_endpoint,
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "response_mode": "query",
            "scope": "openid",
            "state": state,
            "nonce": flow.challenge,
            "code_challenge": challenge.decode().rstrip("="),
            "code_challenge_method": "S256",
        },
    )


def _signing_key(jwks: object, token: str) -> RSAPublicKey:
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
        raise invalid()
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        raise invalid()
    keys = [key for key in jwks["keys"] if isinstance(key, dict) and key.get("kid") == kid]
    if len(keys) != 1:
        raise invalid()
    key = keys[0]
    if (
        key.get("kty") != "RSA"
        or key.get("alg", "RS256") != "RS256"
        or key.get("use", "sig") != "sig"
        or ("key_ops" in key and key["key_ops"] != ["verify"])
    ):
        raise invalid()
    public = jwt.PyJWK.from_dict(key, algorithm="RS256").key
    if not isinstance(public, RSAPublicKey) or public.key_size < 2048:
        raise invalid()
    return public


def _subject(token: str, jwks: object, flow: BrowserFlow, client_id: str) -> str:
    try:
        claims = jwt.decode(
            token,
            _signing_key(jwks, token),
            algorithms=["RS256"],
            issuer=flow.issuer,
            audience=client_id,
            options={"require": ["iss", "aud", "sub", "exp", "iat", "nonce"]},
            leeway=30,
        )
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError, RecursionError):
        raise invalid() from None
    subject = claims.get("sub")
    audience = claims.get("aud")
    needs_azp = "azp" in claims or (isinstance(audience, list) and len(audience) > 1)
    issued, expires = claims.get("iat"), claims.get("exp")
    if (
        claims.get("iss") != flow.issuer
        or claims.get("nonce") != flow.challenge
        or (needs_azp and claims.get("azp") != client_id)
        or type(issued) is not int
        or type(expires) is not int
        or ("nbf" in claims and type(claims["nbf"]) is not int)
        or issued >= expires
        or issued < datetime.now(UTC).timestamp() - 630
        or not isinstance(subject, str)
        or not subject.isascii()
        or not subject_valid(subject)
    ):
        raise invalid()
    return subject


async def exchange_code(
    client: httpx.AsyncClient,
    flow: BrowserFlow,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code: str,
) -> str:
    config = await _discover(client, flow.issuer)
    response = await _json(
        client,
        "POST",
        config.token_endpoint,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": flow.verifier,
        },
        auth=httpx.BasicAuth(quote_plus(client_id), quote_plus(client_secret)),
    )
    token = response.get("id_token") if isinstance(response, dict) else None
    if not isinstance(token, str) or len(token) > 32768:
        raise invalid()
    jwks = await _json(client, "GET", config.jwks_uri)
    return await asyncio.to_thread(_subject, token, jwks, flow, client_id)
