import base64
import zlib
from datetime import UTC, datetime, timedelta

import lxml.etree as etree
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring as safe_parse
from signxml.algorithms import DigestAlgorithm, SignatureMethod
from signxml.exceptions import SignXMLException
from signxml.verifier import SignatureConfiguration, XMLVerifier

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
_SIGNATURE = SignatureConfiguration(
    location="./",
    signature_methods=frozenset({SignatureMethod.RSA_SHA256}),
    digest_algorithms=frozenset({DigestAlgorithm.SHA256}),
)


def authorization_url(url: str, request_id: str, acs: str, state: str) -> str:
    request = etree.Element(
        _PROTOCOL + "AuthnRequest",
        nsmap={"samlp": _PROTOCOL[1:-1], "saml": _ASSERTION[1:-1]},
        ID=request_id,
        Version="2.0",
        IssueInstant=datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        Destination=url,
        AssertionConsumerServiceURL=acs,
        ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
    )
    etree.SubElement(request, _ASSERTION + "Issuer").text = acs
    etree.SubElement(request, _PROTOCOL + "NameIDPolicy", Format=_PERSISTENT, AllowCreate="true")
    compressed = zlib.compress(etree.tostring(request), wbits=-15)
    return with_query(
        url, {"SAMLRequest": base64.b64encode(compressed).decode(), "RelayState": state}
    )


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


def _verified(
    node: etree._Element, cert: x509.Certificate, parser: etree.XMLParser
) -> etree._Element:
    sig = _one(node, _DS + "Signature")
    signed_info = _one(sig, _DS + "SignedInfo")
    reference = _one(signed_info, _DS + "Reference")
    reference_id = node.get("ID")
    if not reference_id or reference.get("URI") != "#" + reference_id:
        raise invalid()
    transforms = _one(reference, _DS + "Transforms")
    algorithms = [transform.get("Algorithm") for transform in transforms]
    if algorithms != [_ENVELOPED] and not (
        len(algorithms) == 2 and algorithms[0] == _ENVELOPED and algorithms[1] in _C14N
    ):
        raise invalid()
    result = XMLVerifier().verify(
        node, x509_cert=cert, parser=parser, id_attribute="ID", expect_config=_SIGNATURE
    )
    if isinstance(result, list):
        raise invalid()
    signed = result.signed_xml
    if signed is None or signed.tag != node.tag or signed.get("ID") != reference_id:
        raise invalid()
    return signed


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
        if root.find(_DS + "Signature") is not None:
            signed_root = _verified(root, cert, parser)
            _check_response(signed_root, flow, acs, now)
            assertion = _one(signed_root, _ASSERTION + "Assertion")
        else:
            assertion = _verified(assertion, cert, parser)
        return _subject(assertion, flow, acs, now)
    except (
        SignXMLException,
        DefusedXmlException,
        SyntaxError,
        etree.LxmlError,
        ValueError,
        OverflowError,
        TypeError,
    ):
        raise invalid() from None
