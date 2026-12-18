import json
import re
from dataclasses import dataclass
from typing import Annotated, Literal, cast
from uuid import UUID

from pydantic import BaseModel, Field, StrictBool, StringConstraints, field_validator

URN = "urn:ietf:params:scim:schemas:"
USER = f"{URN}core:2.0:User"
GROUP = f"{URN}core:2.0:Group"
PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
LIST = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"
MAX_PAGE = 100
MAX_MEMBERS = 1000


type Resource = Literal["Users", "Groups"]
type ReadResource = Literal["User", "Group"]
type ShortText = Annotated[str, StringConstraints(strict=True, max_length=512)]
type RequiredText = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=512)
]


class ScimError(Exception):
    def __init__(self, status: int, detail: str, kind: str | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.kind = kind


def invalid(detail: str, kind: str = "invalidValue") -> ScimError:
    return ScimError(400, detail, kind)


class Name(BaseModel):
    formatted: ShortText | None = None
    family_name: ShortText | None = Field(default=None, alias="familyName")
    given_name: ShortText | None = Field(default=None, alias="givenName")
    middle_name: ShortText | None = Field(default=None, alias="middleName")
    honorific_prefix: ShortText | None = Field(default=None, alias="honorificPrefix")
    honorific_suffix: ShortText | None = Field(default=None, alias="honorificSuffix")


class Email(BaseModel):
    value: RequiredText
    type: ShortText | None = None
    primary: StrictBool | None = None


def read_active(value: object) -> object:
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower() == "true"
    return value


class UserInput(BaseModel):
    user_name: RequiredText = Field(alias="userName")
    external_id: RequiredText | None = Field(default=None, alias="externalId")
    active: StrictBool = True
    display_name: ShortText | None = Field(default=None, alias="displayName")
    name: Name | None = None
    emails: Annotated[list[Email], Field(max_length=25)] | None = None

    @field_validator("active", mode="before")
    @classmethod
    def parse_active(cls, value: object) -> object:
        return read_active(value)


class MemberInput(BaseModel):
    value: UUID


class GroupInput(BaseModel):
    display_name: RequiredText = Field(alias="displayName")
    external_id: RequiredText | None = Field(default=None, alias="externalId")
    members: Annotated[list[MemberInput], Field(max_length=MAX_MEMBERS)] = Field(default=[])


class Operation(BaseModel):
    op: Literal["add", "remove", "replace"]
    path: ShortText | None = None
    value: object = None

    @field_validator("op", mode="before")
    @classmethod
    def parse_op(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value


class PatchInput(BaseModel):
    Operations: Annotated[list[Operation], Field(min_length=1, max_length=100)]


class LinkInput(BaseModel):
    user_id: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


def canonical_fields(fields: dict[str, object], names: tuple[str, ...]) -> dict[str, object]:
    keys = {key.lower(): key for key in names}
    return {keys.get(key.lower(), key): value for key, value in fields.items()}


def wire_fields(model: type[BaseModel]) -> tuple[str, ...]:
    return tuple(field.alias or name for name, field in model.model_fields.items())


def validate_schema(body: dict[str, object], schema: str) -> None:
    schemas = next((value for key, value in body.items() if key.lower() == "schemas"), [schema])
    if not isinstance(schemas, list) or schema not in schemas:
        raise invalid("Missing required schema", "invalidSyntax")


@dataclass(frozen=True, slots=True)
class EqualityFilter:
    attribute: str
    value: str | UUID | bool


_JSON_STRING = r'"(?:[^"\\]|\\.)*"'
_EQ = re.compile(rf"\s*([\w.]+)\s+eq\s+({_JSON_STRING}|true|false)\s*", re.IGNORECASE | re.ASCII)
_MEMBER_PATH = re.compile(rf"members\[\s*value\s+eq\s+({_JSON_STRING})\s*\]", re.IGNORECASE)


def parse_filter(resource: Resource, expression: str | None) -> EqualityFilter | None:
    if expression is None:
        return None
    match = _EQ.fullmatch(expression) if len(expression) <= 1024 else None
    if match is None:
        raise invalid("Expected a single eq filter", "invalidFilter")
    field, literal = match.groups()
    field = field.lower()
    expected = (
        {"id", "username", "externalid", "active"}
        if resource == "Users"
        else {"id", "displayname", "externalid", "members.value"}
    )
    if field not in expected or literal.startswith('"') == (field == "active"):
        raise invalid("Unsupported filter attribute or value", "invalidFilter")
    try:
        if field == "active":
            return EqualityFilter(field, literal.lower() == "true")
        value: str = json.loads(literal)
        value.encode("utf-8")
        if "\x00" in value:
            raise ValueError
        if field in {"id", "members.value"}:
            return EqualityFilter(field, UUID(value))
        return EqualityFilter(field, value.casefold() if field == "username" else value)
    except (UnicodeError, ValueError) as exc:
        raise invalid("Invalid filter value", "invalidFilter") from exc


def member_path(path: str) -> UUID:
    match = _MEMBER_PATH.fullmatch(path)
    if match is None:
        raise invalid("Unsupported group path", "invalidPath")
    try:
        return UUID(json.loads(match[1]))
    except ValueError as exc:
        raise invalid("Invalid member identifier", "invalidPath") from exc


def _patch_name(current: dict[str, object], path: str, operation: Operation) -> None:
    fields = {key.lower(): key for key in wire_fields(Name)}
    key = fields.get(path)
    if key is None:
        raise invalid("Unsupported name sub-attribute", "invalidPath")
    saved = current.get("name")
    name = (
        Name.model_validate(saved).model_dump(by_alias=True, exclude_none=True)
        if saved is not None
        else {}
    )
    if operation.op == "remove":
        name.pop(key, None)
    else:
        name[key] = operation.value
    current["name"] = name


def _write_user_fields(current: dict[str, object], values: dict[str, object], *, add: bool) -> None:
    if add and "emails" in values:
        saved = current.get("emails")
        requested = values["emails"]
        if not isinstance(requested, list):
            raise invalid("Expected an emails array")
        emails = list(cast(list[object], saved)) if isinstance(saved, list) else []
        for email in cast(list[object], requested):
            if email not in emails:
                emails.append(email)
        values["emails"] = emails
    if add and "name" in values and current.get("name") is not None:
        saved_name = Name.model_validate(current["name"]).model_dump(
            by_alias=True, exclude_none=True
        )
        new_name = Name.model_validate(values["name"]).model_dump(by_alias=True, exclude_unset=True)
        values["name"] = saved_name | new_name
    current.update(values)


def apply_user_patch(current: dict[str, object], operation: Operation) -> None:
    # Validate attribute paths explicitly; id and groups cannot be written here.
    fields = wire_fields(UserInput)
    allowed = {key.lower(): key for key in fields}
    value = operation.value
    if operation.path is None and operation.op != "remove" and isinstance(value, dict):
        values = cast(dict[str, object], value)
        for field in values:
            if field.lower() not in allowed:
                raise invalid("Unsupported User attribute", "invalidPath")
        _write_user_fields(current, canonical_fields(values, fields), add=operation.op == "add")
        return
    path = (operation.path or "").lower()
    if path.startswith("name."):
        _patch_name(current, path.removeprefix("name."), operation)
        return
    key = allowed.get(path)
    if key is None:
        raise invalid("Unsupported User path", "invalidPath")
    if operation.op == "remove":
        if key in {"userName", "active"}:
            raise invalid("Cannot remove userName or active", "mutability")
        current.pop(key, None)
    else:
        if operation.value is None:
            raise invalid("PATCH operation requires a value")
        _write_user_fields(current, {key: value}, add=operation.op == "add")


def group_member_values(value: object) -> set[UUID]:
    if not isinstance(value, list):
        raise invalid("Expected a members array")
    items = cast(list[object], value)
    if len(items) > MAX_MEMBERS:
        raise invalid(f"Expected a members array of up to {MAX_MEMBERS} entries")
    return {MemberInput.model_validate(item).value for item in items}


def apply_group_patch(
    fields: dict[str, object], members: set[UUID], operation: Operation
) -> set[UUID]:
    path = (operation.path or "").lower()
    if path == "members":
        if operation.op == "remove":
            return (
                set() if operation.value is None else members - group_member_values(operation.value)
            )
        requested = group_member_values(operation.value)
        return members | requested if operation.op == "add" else requested
    if path.startswith("members[") and operation.op == "remove" and operation.path:
        return members - {member_path(operation.path)}
    if path in {"displayname", "externalid"}:
        key = "displayName" if path == "displayname" else "externalId"
        fields[key] = None if operation.op == "remove" else operation.value
        return members
    value = operation.value
    if operation.path is None and operation.op != "remove" and isinstance(value, dict):
        requested_fields = canonical_fields(cast(dict[str, object], value), wire_fields(GroupInput))
        if requested_fields.keys() - {"displayName", "externalId", "members"}:
            raise invalid("Unsupported Group attribute", "invalidPath")
        if "members" in requested_fields:
            requested = group_member_values(requested_fields.pop("members"))
            members = members | requested if operation.op == "add" else requested
        fields.update(requested_fields)
        return members
    raise invalid("Unsupported Group path", "invalidPath")
