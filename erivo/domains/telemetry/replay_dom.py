from typing import Any, cast

from erivo.domains.pipeline.scrub import FILTERED

# Replay only inert DOM, positions and interaction markers. Never retain recorded text,
# form values, URLs, CSS, canvas, iframes or arbitrary plugin/breadcrumb payloads.
_TAGS = frozenset(
    [
        "html",
        "head",
        "body",
        "main",
        "section",
        "header",
        "footer",
        "nav",
        "div",
        "span",
        "a",
        "button",
        "p",
        "pre",
        "code",
        "blockquote",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "dl",
        "dt",
        "dd",
        "form",
        "label",
        "fieldset",
        "legend",
        "input",
        "select",
        "option",
        "textarea",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "img",
        "picture",
        "details",
        "summary",
        "b",
        "i",
        "em",
        "strong",
        "small",
        "br",
        "hr",
        "article",
        "aside",
        "figure",
        "figcaption",
        "time",
    ]
)
_NUMERIC = frozenset(("width", "height", "colspan", "rowspan", "rows", "cols", "size"))
_BOOLEAN = frozenset(("disabled", "checked", "selected", "multiple", "open", "hidden"))
_INPUT_TYPES = frozenset(("checkbox", "radio", "button", "submit", "reset", "range", "number"))


def _object(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _objects(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [_object(item) for item in cast(list[Any], value)]


def _numbers(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {
        key: value
        for key in keys
        if isinstance(value := data.get(key), (int, float))
        and not isinstance(value, bool)
        and -(10**16) < value < 10**16
    }


def _attrs(value: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, raw in _object(value).items():
        if key in _NUMERIC and isinstance(raw, (str, int)):
            text = str(raw)
            if text.isascii() and text.isdigit() and len(text) <= 5:
                result[key] = text
        elif key in _BOOLEAN and (raw is None or isinstance(raw, (str, bool))):
            result[key] = None if raw is None or raw is False else ""
        elif key == "type" and isinstance(raw, str) and raw in _INPUT_TYPES:
            result[key] = raw
        elif key == "rr_value" or key == "value":
            result[key] = FILTERED
    return result


def _node(raw: Any, depth: int = 0) -> dict[str, Any]:
    value = _object(raw)
    node = _numbers(value, "id", "type", "rootId")
    if depth > 64 or "id" not in node or node.get("type") not in (0, 1, 2, 3, 4, 5):
        raise ValueError("Invalid replay node")
    kind = node["type"]
    if kind == 1:  # document type
        node.update(name="html", publicId="", systemId="")
    if kind in (3, 4, 5):
        content = value.get("textContent")
        node["textContent"] = (
            FILTERED if kind == 3 and isinstance(content, str) and content.strip() else ""
        )
    if kind == 2:
        tag = value.get("tagName")
        node["tagName"] = tag if isinstance(tag, str) and tag in _TAGS else "div"
        node["attributes"] = _attrs(value.get("attributes"))
    if kind in (0, 2):
        node["childNodes"] = [
            _node(child, depth + 1) for child in _objects(value.get("childNodes"))
        ]
        for key in ("isShadowHost", "isShadow"):
            if value.get(key) is True:
                node[key] = True
    return node


def _incremental(data: dict[str, Any]) -> dict[str, Any] | None:
    fields = _numbers(data, "source")
    source = fields.get("source")
    if source == 0:  # DOM mutation
        fields.update(
            adds=[
                item | {"node": _node(row.get("node")), "nextId": item.get("nextId")}
                for row in _objects(data.get("adds"))
                if "parentId" in (item := _numbers(row, "parentId", "nextId", "previousId"))
            ],
            removes=[_numbers(row, "parentId", "id") for row in _objects(data.get("removes"))],
            texts=[
                _numbers(row, "id") | {"value": FILTERED if row.get("value") else ""}
                for row in _objects(data.get("texts"))
            ],
            attributes=[
                _numbers(row, "id") | {"attributes": _attrs(row.get("attributes"))}
                for row in _objects(data.get("attributes"))
            ],
        )
    elif source in (1, 6, 12):  # move, touch move, drag
        fields["positions"] = [
            _numbers(row, "id", "x", "y", "timeOffset") for row in _objects(data.get("positions"))
        ]
    elif source in (2, 3):  # mouse interaction, scroll
        fields.update(_numbers(data, "type", "id", "x", "y"))
    elif source == 4:  # viewport resize
        fields.update(_numbers(data, "width", "height"))
    elif source == 5:  # input
        fields.update(_numbers(data, "id"), text=FILTERED, isChecked=data.get("isChecked") is True)
    else:
        return None
    return fields


def sanitize_events(events: list[Any]) -> list[dict[str, Any]]:
    if len(events) > 20_000:
        raise ValueError("Too many replay events")
    result: list[dict[str, Any]] = []
    for raw in events:
        event = _object(raw)
        header = _numbers(event, "type", "timestamp")
        if "timestamp" not in header:
            continue
        data = _object(event.get("data"))
        match header.get("type"):
            case 0 | 1:  # DOMContentLoaded, load
                clean = {}
            case 2:  # full snapshot
                clean = {
                    "node": _node(data.get("node")),
                    "initialOffset": _numbers(_object(data.get("initialOffset")), "left", "top"),
                }
            case 3:
                clean = _incremental(data)
                if clean is None:
                    continue
            case 4:  # meta
                clean = _numbers(data, "width", "height") | {"href": "about:blank"}
            case _:
                continue
        result.append(header | {"data": clean})
    return result
