from erivo.domains.scim.protocol import GROUP, MAX_PAGE, URN, USER, ScimError


def configuration() -> dict[str, object]:
    return {
        "schemas": [f"{URN}core:2.0:ServiceProviderConfig"],
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": MAX_PAGE},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [
            {
                "type": "oauthbearertoken",
                "name": "Bearer token",
                "description": "Erivo organization owner's scoped API token",
                "specUri": "https://www.rfc-editor.org/rfc/rfc6750",
                "primary": True,
            }
        ],
    }


def resource_types() -> list[dict[str, object]]:
    return [
        {
            "schemas": [f"{URN}core:2.0:ResourceType"],
            "id": name,
            "name": name,
            "endpoint": f"/{name}s",
            "schema": schema,
        }
        for name, schema in [("User", USER), ("Group", GROUP)]
    ]


def _attribute(
    name: str,
    kind: str = "string",
    *,
    required: bool = False,
    unique: str = "none",
    case_exact: bool = False,
    multiple: bool = False,
    children: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    value: dict[str, object] = {
        "name": name,
        "type": kind,
        "required": required,
        "uniqueness": unique,
        "caseExact": case_exact,
        "multiValued": multiple,
        "mutability": "readWrite",
        "returned": "default",
    }
    if children is not None:
        value["subAttributes"] = children
    return value


def schemas() -> list[dict[str, object]]:
    attributes = [
        [
            _attribute("userName", required=True, unique="server"),
            _attribute("active", "boolean"),
            _attribute("displayName"),
            _attribute(
                "name",
                "complex",
                children=[
                    _attribute(field)
                    for field in (
                        "formatted",
                        "familyName",
                        "givenName",
                        "middleName",
                        "honorificPrefix",
                        "honorificSuffix",
                    )
                ],
            ),
            _attribute(
                "emails",
                "complex",
                multiple=True,
                children=[
                    _attribute("value"),
                    _attribute("type"),
                    _attribute("primary", "boolean"),
                ],
            ),
        ],
        [
            _attribute("displayName", required=True),
            _attribute(
                "members",
                "complex",
                multiple=True,
                children=[
                    {
                        **_attribute("value", required=True, case_exact=True),
                        "mutability": "immutable",
                    },
                    {
                        **_attribute("$ref", "reference"),
                        "mutability": "immutable",
                        "referenceTypes": ["User"],
                    },
                ],
            ),
        ],
    ]
    return [
        {
            "schemas": [f"{URN}core:2.0:Schema"],
            "id": schema,
            "name": name,
            "attributes": fields,
        }
        for schema, name, fields in zip((USER, GROUP), ("User", "Group"), attributes, strict=True)
    ]


def discovery_detail(entries: list[dict[str, object]], resource_id: str) -> dict[str, object]:
    for entry in entries:
        if entry["id"] == resource_id:
            return entry
    raise ScimError(404, "Resource not found")
