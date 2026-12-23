from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import Request

from erivo.api.live import stream
from erivo.domains.scim.protocol import EqualityFilter, ScimError, member_path, parse_filter
from erivo.domains.telemetry.sql_normalization import normalize_sql


def test_scim_filter_preserves_escaped_strings_and_case_insensitivity():
    assert parse_filter("Users", r'userName EQ "A\"B"') == EqualityFilter("username", 'a"b')
    assert parse_filter("Users", "active EQ TRUE") == EqualityFilter("active", True)
    identifier = uuid4()
    assert parse_filter("Groups", f'members.value eq "{identifier}"') == EqualityFilter(
        "members.value", identifier
    )
    assert member_path(f'members[value eq "{identifier}"]') == identifier


@pytest.mark.parametrize(
    "expression",
    [
        'userName eq "x" and active eq true',
        'active eq "true"',
        'userName co "x"',
        'externalId eq "\\q"',
        'id eq "bad"',
        'groups.value eq "x"',
    ],
)
def test_scim_filter_remains_restricted(expression):
    with pytest.raises(ScimError) as error:
        parse_filter("Users", expression)
    assert error.value.kind == "invalidFilter"


@pytest.mark.parametrize(
    "statement",
    [
        "select 1 /*+ hint */",
        "select 1 /*!50000 select */",
        "select 1; select 2",
        "select 'unterminated",
        "select 1 /* unterminated",
    ],
)
def test_sql_normalization_rejects_ambiguous_evidence(statement):
    assert normalize_sql(statement) is None


def test_sql_normalization_masks_mixed_driver_bindings():
    assert normalize_sql("select %s, %(id)s, :name, $1, @foo, ?123, E'private'") == (
        "select ?, ?, ?, ?, ?, ?, ?"
    )


async def test_live_sse_frames_and_unsubscribes():
    queue = AsyncMock()
    queue.get.side_effect = [b"hidden", b"allowed"]
    live = Mock()
    live.subscribe.return_value = queue
    live.visible_batch = AsyncMock(side_effect=[None, b'{"type":"batch","issues":[]}'])
    organizations = Mock()
    organizations.get = AsyncMock(return_value=SimpleNamespace(organization=SimpleNamespace(id=1)))
    user = Mock()
    request = Request({"type": "http", "headers": [(b"authorization", b"Bearer test")]})
    response = await stream("demo", request, user, live, organizations)
    iterator = response.body_iterator
    try:
        assert (await anext(iterator)).encode() == b": connected\n\n"
        assert (
            await anext(iterator)
        ).encode() == b'event: batch\ndata: {"type":"batch","issues":[]}\n\n'
        assert live.visible_batch.await_count == 2
    finally:
        await iterator.aclose()
    live.unsubscribe.assert_called_once_with(1, queue)
