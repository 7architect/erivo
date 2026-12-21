from erivo.mcp.shaping import MAX_FRAMES, compact_event, compact_transaction, fit


def test_compact_event_drops_pii_and_large_context() -> None:
    event = {
        "eventID": "abc",
        "title": "boom",
        "user": {"id": "u1", "email": "a@b.c", "ip_address": "127.0.0.1"},
        "request": {
            "url": "https://example.com",
            "method": "GET",
            "headers": {"cookie": "secret"},
        },
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "boom",
                    "stacktrace": {
                        "frames": [
                            {"filename": f"file{i}.py", "lineno": i} for i in range(MAX_FRAMES + 10)
                        ]
                    },
                }
            ]
        },
        "breadcrumbs": {
            "values": [
                {"timestamp": i, "message": f"crash {i}", "category": "console"} for i in range(100)
            ]
        },
    }

    result = compact_event(event)

    assert result["user"] == {"id": "u1"}
    assert result["request"] == {"url": "https://example.com", "method": "GET"}
    assert len(result["exception"]["values"][0]["stacktrace"]["frames"]) == MAX_FRAMES
    assert len(result["breadcrumbs"]) == 50
    assert "headers" not in result["request"]


def test_compact_transaction_drops_payload_and_limits_spans() -> None:
    transaction = {
        "id": "t1",
        "name": "/checkout",
        "payload": {"huge": "x" * 1000},
        "spans": [{"span_id": str(index), "op": "db"} for index in range(500)],
    }

    result = compact_transaction(transaction)

    assert "payload" not in result
    assert result["span_count"] == 500
    assert len(result["spans"]) == 200


def test_fit_marks_truncated() -> None:
    result = fit({"eventID": "abc", "blob": "x" * (300 * 1024)})

    assert result["truncated"] is True


def test_malformed_optional_sections_and_large_message_are_bounded():
    import orjson

    from erivo.mcp.shaping import MAX_TOOL_BYTES

    result = compact_event(
        {
            "message": "界" * 100_000,
            "eventID": "keep",
            "contexts": "unexpected",
            "breadcrumbs": {"values": [None]},
            "exception": {"values": [False, {"stacktrace": {"frames": [None]}}]},
        }
    )
    assert len(orjson.dumps(result)) <= MAX_TOOL_BYTES
    assert result["summary"]["eventID"] == "keep"
