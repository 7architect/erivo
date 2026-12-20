from dataclasses import dataclass
from typing import Annotated, Literal, cast
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
)
from scim2_models import Group, PatchOperation, Path, ScimFilter, User
from scim2_models.exceptions import SCIMException
from scim2_models.path import CompareOperator, Comparison, ValuePath
from scim2_models.resources.user import Name as ScimName

URN = "urn:ietf:params:scim:schemas:"
USER = str(User.__schema__)
GROUP = str(Group.__schema__)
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


class Name(ScimName):
    # Reuse the standard SCIM complex attribute; retain our directory input limits.
    model_config = ConfigDict(extra="ignore")

    @field_validator("*", mode="before")
    @classmethod
    def bounded_text(cls, value: object) -> str | None:
        if value is not None and (not isinstance(value, str) or len(value) > 512):
            raise ValueError("Expected text of at most 512 characters")
        return value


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
    op: PatchOperation.Op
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
    return tuple(
        field.serialization_alias or field.alias or name
        for name, field in model.model_fields.items()
    )


def validate_schema(body: dict[str, object], schema: str) -> None:
    schemas = next((value for key, value in body.items() if key.lower() == "schemas"), [schema])
    if not isinstance(schemas, list) or schema not in schemas:
        raise invalid("Missing required schema", "invalidSyntax")


@dataclass(frozen=True, slots=True)
class EqualityFilter:
    attribute: str
    value: str | UUID | bool


def _equality(node: object) -> tuple[str, str | bool]:
    if not isinstance(node, Comparison) or node.op != CompareOperator.eq or node.attr_path.uri:
        raise ValueError("Expected a single eq filter")
    field = str(node.attr_path).lower()
    value = node.value
    if isinstance(value, str):
        value.encode("utf-8")
        if "\x00" in value:
            raise ValueError("Invalid filter value")
    elif not isinstance(value, bool):
        raise ValueError("Unsupported filter value")
    return field, value


def parse_filter(resource: Resource, expression: str | None) -> EqualityFilter | None:
    if expression is None:
        return None
    try:
        # Keep the existing restricted single-comparison query contract and its length cap.
        if len(expression) > 1024:
            raise ValueError
        field, value = _equality(ScimFilter(expression).ast)
        expected = (
            {"id", "username", "externalid", "active"}
            if resource == "Users"
            else {"id", "displayname", "externalid", "members.value"}
        )
        if field not in expected or isinstance(value, bool) != (field == "active"):
            raise ValueError
        if isinstance(value, bool):
            return EqualityFilter(field, value)
        if field in {"id", "members.value"}:
            return EqualityFilter(field, UUID(value))
        return EqualityFilter(field, value.casefold() if field == "username" else value)
    except (SCIMException, UnicodeError, ValueError, RecursionError) as exc:
        raise invalid("Invalid or unsupported eq filter", "invalidFilter") from exc


def member_path(path: str) -> UUID:
    try:
        node = Path(path).ast
        if (
            not isinstance(node, ValuePath)
            or str(node.attr_path).lower() != "members"
            or node.sub_attr is not None
        ):
            raise ValueError
        field, value = _equality(node.val_filter)
        if field != "value" or not isinstance(value, str):
            raise ValueError
        return UUID(value)
    except (SCIMException, UnicodeError, ValueError, RecursionError) as exc:
        raise invalid("Unsupported group path", "invalidPath") from exc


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
