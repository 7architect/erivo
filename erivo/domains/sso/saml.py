import base64
from datetime import UTC, datetime, timedelta
from html import escape
from urllib.parse import urlsplit

import lxml.etree as etree
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring as safe_parse
from onelogin.saml2.authn_request import OneLogin_Saml2_Authn_Request
from onelogin.saml2.errors import OneLogin_Saml2_Error, OneLogin_Saml2_ValidationError
from onelogin.saml2.response import OneLogin_Saml2_Response
from onelogin.saml2.settings import OneLogin_Saml2_Settings

from erivo.domains.sso.protocol import invalid, subject_valid, with_query
from erivo.domains.sso.schemas import BrowserFlow

_ASSERTION = "{urn:oasis:names:tc:SAML:2.0:assertion}"
_PROTOCOL = "{urn:oasis:names:tc:SAML:2.0:protocol}"
_DS = "{http://www.w3.org/2000/09/xmldsig#}"
_SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
_PERSISTENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent"
_BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
_SKEW = timedelta(seconds=30)
_ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"
_C14N = {
    "http://www.w3.org/2001/10/xml-exc-c14n#",
    "http://www.w3.org/TR/2001/REC-xml-c14n-20010315",
    "http://www.w3.org/2006/12/xml-c14n11",
}


def _settings(acs: str, issuer: str, url: str, cert: str) -> OneLogin_Saml2_Settings:
    return OneLogin_Saml2_Settings(
        {
            "strict": True,
            "sp": {
                "entityId": acs,
                "assertionConsumerService": {"url": acs},
                "NameIDFormat": _PERSISTENT,
            },
            "idp": {
                "entityId": issuer,
                "singleSignOnService": {"url": url},
                "x509cert": cert,
            },
            "security": {
                "requestedAuthnContext": False,
                "wantAttributeStatement": False,
                "rejectDeprecatedAlgorithm": True,
            },
        }
    )


def authorization_url(url: str, issuer: str, acs: str, state: str, cert: str) -> tuple[str, str]:
    # The toolkit interpolates the configured destination into an XML template.
    request = OneLogin_Saml2_Authn_Request(_settings(acs, issuer, escape(url, quote=True), cert))
    return with_query(
        url, {"SAMLRequest": request.get_request(), "RelayState": state}
    ), request.get_id()


def _one(node: etree._Element, tag: str) -> etree._Element:
    matches = node.findall(tag)
    if len(matches) != 1:
        raise invalid()
    return matches[0]


def _text(node: etree._Element) -> str:
    if len(node) or not node.text:
        raise invalid()
    return node.text


def _instant(value: str | None) -> datetime:
    instant = datetime.fromisoformat(value or "")
    if instant.tzinfo is None:
        raise invalid()
    return instant


def _recent(instant: str | None, now: datetime) -> None:
    if not now - timedelta(minutes=10) - _SKEW <= _instant(instant) <= now + _SKEW:
        raise invalid()


def _window(node: etree._Element, now: datetime) -> None:
    expiry = _instant(node.get("NotOnOrAfter"))
    if expiry <= now - _SKEW:
        raise invalid()
    if (start := node.get("NotBefore")) is not None:
        not_before = _instant(start)
        if not_before > now + _SKEW or not_before >= expiry:
            raise invalid()


def _check_signature(node: etree._Element) -> None:
    # Preserve Erivo's narrow signature policy before handing verification to XMLSec.
    sig = _one(node, _DS + "Signature")
    signed_info = _one(sig, _DS + "SignedInfo")
    reference = _one(signed_info, _DS + "Reference")
    reference_id = node.get("ID")
    if (
        not reference_id
        or reference.get("URI") != "#" + reference_id
        or _one(signed_info, _DS + "SignatureMethod").get("Algorithm")
        != "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"
        or _one(reference, _DS + "DigestMethod").get("Algorithm")
        != "http://www.w3.org/2001/04/xmlenc#sha256"
    ):
        raise invalid()
    transforms = _one(reference, _DS + "Transforms")
    algorithms = [transform.get("Algorithm") for transform in transforms]
    if algorithms != [_ENVELOPED] and not (
        len(algorithms) == 2 and algorithms[0] == _ENVELOPED and algorithms[1] in _C14N
    ):
        raise invalid()


def _check_ids(root: etree._Element) -> None:
    seen: set[str] = set()
    for element in root.iter():
        for attribute, value in element.attrib.items():
            if etree.QName(attribute).localname != "ID":
                continue
            if attribute != "ID" or not value or value in seen:
                raise invalid()
            seen.add(value)


def _check_response(root: etree._Element, flow: BrowserFlow, acs: str, now: datetime) -> None:
    status = _one(_one(root, _PROTOCOL + "Status"), _PROTOCOL + "StatusCode")
    if (
        root.tag != _PROTOCOL + "Response"
        or root.get("Version") != "2.0"
        or not root.get("ID")
        or root.get("InResponseTo") != flow.challenge
        or root.get("Destination") != acs
        or status.get("Value") != _SUCCESS
        or _text(_one(root, _ASSERTION + "Issuer")) != flow.issuer
    ):
        raise invalid()
    _recent(root.get("IssueInstant"), now)


def _check_conditions(assertion: etree._Element, acs: str, now: datetime) -> None:
    conditions = _one(assertion, _ASSERTION + "Conditions")
    _window(conditions, now)
    restrictions = conditions.findall(_ASSERTION + "AudienceRestriction")
    if not restrictions or not all(
        any(_text(audience) == acs for audience in restriction.findall(_ASSERTION + "Audience"))
        for restriction in restrictions
    ):
        raise invalid()
    if any(
        child.tag not in {_ASSERTION + "AudienceRestriction", _ASSERTION + "OneTimeUse"}
        for child in conditions
    ):
        raise invalid()


def _subject(assertion: etree._Element, flow: BrowserFlow, acs: str, now: datetime) -> str:
    if (
        assertion.get("Version") != "2.0"
        or not assertion.get("ID")
        or _text(_one(assertion, _ASSERTION + "Issuer")) != flow.issuer
    ):
        raise invalid()
    _recent(assertion.get("IssueInstant"), now)
    _check_conditions(assertion, acs, now)
    authn = _one(assertion, _ASSERTION + "AuthnStatement")
    session_end = authn.get("SessionNotOnOrAfter")
    if _instant(authn.get("AuthnInstant")) > now + _SKEW or (
        session_end is not None and _instant(session_end) <= now - _SKEW
    ):
        raise invalid()
    subject = _one(assertion, _ASSERTION + "Subject")
    name_id = _one(subject, _ASSERTION + "NameID")
    confirmation = _one(subject, _ASSERTION + "SubjectConfirmation")
    data = _one(confirmation, _ASSERTION + "SubjectConfirmationData")
    _window(data, now)
    value = _text(name_id)
    if (
        confirmation.get("Method") != _BEARER
        or data.get("Recipient") != acs
        or data.get("InResponseTo") != flow.challenge
        or name_id.get("Format") != _PERSISTENT
        or name_id.get("NameQualifier", flow.issuer) != flow.issuer
        or name_id.get("SPNameQualifier", acs) != acs
        or name_id.get("SPProvidedID") is not None
        or not subject_valid(value)
    ):
        raise invalid()
    return value


def verify_response(encoded: str, flow: BrowserFlow, acs: str, pinned_pem: str) -> str:
    now = datetime.now(UTC)
    try:
        xml = base64.b64decode(encoded, validate=True)
        safe_parse(xml, forbid_dtd=True, forbid_entities=True, forbid_external=True)
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        root = etree.fromstring(xml, parser)
        _check_ids(root)
        _check_response(root, flow, acs, now)
        assertion = _one(root, _ASSERTION + "Assertion")
        if sum(1 for _ in root.iter(_ASSERTION + "Assertion")) != 1:
            raise invalid()
        cert = x509.load_pem_x509_certificate(pinned_pem.encode())
        key = cert.public_key()
        if (
            not cert.not_valid_before_utc <= now < cert.not_valid_after_utc
            or not isinstance(key, RSAPublicKey)
            or key.key_size < 2048
        ):
            raise invalid()
        signed = [node for node in (root, assertion) if node.find(_DS + "Signature") is not None]
        if not signed:
            raise invalid()
        for node in signed:
            _check_signature(node)
        # OneLogin validates signature references, the SAML schema and the SP-initiated
        # response. The expected origin comes from configuration, never request headers.
        response = OneLogin_Saml2_Response(_settings(acs, flow.issuer, acs, pinned_pem), encoded)
        parsed = urlsplit(acs)
        if not response.is_valid(
            {"https": "on", "http_host": parsed.netloc, "script_name": parsed.path},
            request_id=flow.challenge,
        ):
            raise invalid()
        # The toolkit permits broader clock drift/subject confirmations than Erivo.
        # Keep our existing stricter whitelists, exact destination and time policy.
        return _subject(assertion, flow, acs, now)
    except (
        OneLogin_Saml2_Error,
        OneLogin_Saml2_ValidationError,
        DefusedXmlException,
        SyntaxError,
        etree.LxmlError,
        ValueError,
        OverflowError,
        TypeError,
    ):
        raise invalid() from None
