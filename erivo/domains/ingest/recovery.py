import argparse
import asyncio
import json
import re
import sys
from typing import cast

from redis.asyncio import Redis

from erivo.core.settings import Settings
from erivo.core.valkey import create_valkey
from erivo.domains.ingest.buffer import DEAD, STREAM, BufferFullError

REPLAY = """
local record = redis.call('XRANGE', KEYS[1], ARGV[1], ARGV[1], 'COUNT', 1)
if #record == 0 then return 0 end
if redis.call('XLEN', KEYS[2]) >= tonumber(ARGV[2]) then return -1 end
local fields = record[1][2]
local payload = {}
for i=1,#fields,2 do
    if fields[i] ~= 'error' and fields[i] ~= 'attempts' then
        table.insert(payload, fields[i])
        table.insert(payload, fields[i+1])
    end
end
local id = redis.call('XADD', KEYS[2], '*', unpack(payload))
redis.call('XDEL', KEYS[1], ARGV[1])
return id
"""


async def dead_letters(redis: Redis, limit: int, after: str | None = None) -> list[dict[str, str]]:
    if not 1 <= limit <= 100:
        raise ValueError("Expected 1 to 100 records")
    result: list[dict[str, str]] = []
    cursor = f"({after}" if after else "-"
    for _ in range(limit):
        page = cast(
            "list[tuple[bytes,dict[bytes,bytes]]]", await redis.xrange(DEAD, min=cursor, count=1)
        )
        if not page:
            break
        identifier, fields = page[0]
        cursor = f"({identifier.decode()}"
        result.append(
            {
                "id": identifier.decode(),
                **{
                    field: fields.get(field.encode(), b"").decode(errors="replace")
                    for field in ("pid", "t", "eid", "rcv", "error", "attempts")
                },
            }
        )
    return result


async def replay(redis: Redis, identifier: str, watermark: int) -> str | None:
    if not re.fullmatch(r"[0-9]+-[0-9]+", identifier):
        raise ValueError("Expected a complete stream id")
    result = await redis.eval(REPLAY, 2, DEAD, STREAM, identifier, watermark)
    if result == -1:
        raise BufferFullError()
    return result.decode() if isinstance(result, bytes) else None


async def main() -> None:
    parser = argparse.ArgumentParser(description="Review and requeue individual dead letters")
    commands = parser.add_subparsers(dest="action", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--limit", type=int, default=20, choices=range(1, 101), metavar="1..100")
    listing.add_argument("--after")
    commands.add_parser("replay").add_argument("identifier")
    settings = Settings()
    args = parser.parse_args()
    if not settings.VALKEY_URL:
        parser.error("Recovery requires a persistent Valkey instance")
    redis = create_valkey(settings.VALKEY_URL)
    try:
        if args.action == "list":
            rows = await dead_letters(redis, args.limit, args.after)
            sys.stdout.write(json.dumps(rows, indent=2) + "\n")
        else:
            identifier = await replay(redis, args.identifier, settings.INGEST_BUFFER_HIGH_WATERMARK)
            if not identifier:
                parser.error("Dead letter not found")
            sys.stdout.write(f"Queued as {identifier}\n")
    except BufferFullError:
        parser.error("Ingest queue full; dead letter retained")
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
