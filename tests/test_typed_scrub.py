import orjson
import pytest
import sentry_sdk
from sentry_sdk import logger
from sqlalchemy import select
from test_sdk_batches import CaptureTransport, sdk_entries
from test_sdk_batches import lite as lite

from erivo.domains.pipeline.scrub import FILTERED
from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import LogRecord, Transaction


@pytest.mark.parametrize("scrub_ip", [True, False])
async def test_sdk_typed_ip_attributes_are_scrubbed_before_storage(lite, scrub_ip):
    database, buffer, pipeline = lite
    if scrub_ip:
        async with database.transaction() as session:
            project = await session.get_one(Project, 1)
            project.settings = {"scrub": {"ip": True}}

    ip = "192.0.2.1"
    typed_ip = {"type": "string", "value": ip}
    attributes = {"ip_address": ip, "count": 2}
    transport = CaptureTransport()
    with (
        sentry_sdk.isolation_scope() as scope,
        sentry_sdk.Client(
            transport=transport, default_integrations=False, traces_sample_rate=1.0
        ) as sdk,
    ):
        scope.set_client(sdk)
        with (
            sentry_sdk.start_span(name="root", attributes=attributes),
            sentry_sdk.start_span(name="child", attributes=attributes),
        ):
            logger.info("hello", attributes=attributes)
        sdk.flush()

    [log_entry] = sdk_entries(transport, "log")
    [span_entry] = sdk_entries(transport, "span")
    [raw_log] = orjson.loads(log_entry.payload)["items"]
    assert raw_log["attributes"]["ip_address"] == typed_ip
    raw_spans = orjson.loads(span_entry.payload)["items"]
    assert len(raw_spans) == 2
    assert all(span["attributes"]["ip_address"] == typed_ip for span in raw_spans)

    assert await buffer.put([log_entry, span_entry])
    await pipeline.persist_batch(await buffer.take(10, 100))
    async with database.session() as session:
        [log] = await session.scalars(select(LogRecord))
        [transaction] = await session.scalars(select(Transaction))

    expected_attribute = FILTERED if scrub_ip else typed_ip
    expected_value = FILTERED if scrub_ip else ip
    assert log.attributes["ip_address"] == expected_attribute
    assert log.payload["attributes"]["ip_address"] == expected_attribute
    assert log.attributes["count"] == {"type": "integer", "value": 2}
    [child] = transaction.spans
    for span in (transaction.payload["root"], child):
        assert span["attributes"]["ip_address"] == expected_attribute
        assert span["data"]["ip_address"] == expected_value
        assert span["data"]["count"] == 2
    if scrub_ip:
        assert ip not in repr((log.attributes, log.payload, transaction.payload, transaction.spans))
