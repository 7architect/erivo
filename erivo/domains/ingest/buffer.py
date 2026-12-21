import asyncio
import hashlib
import time
from dataclasses import dataclass
from typing import Protocol, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError

STREAM = "ingest:events"
GROUP = "pipeline"
DEAD = "ingest:dead"

ENQUEUE = """
if redis.call('EXISTS', KEYS[2]) == 1 then return 0 end
local n = tonumber(ARGV[1]); local len = redis.call('XLEN',KEYS[1])
if len+n > tonumber(ARGV[2]) then return -1 end
for i=1,n do
 local j=3+(i-1)*14
 redis.call('XADD',KEYS[1],'*',unpack(ARGV,j,j+13))
end
redis.call('SET',KEYS[2],'1','EX',600)
return 1
"""


MOVE_TO_DEAD = """
local p = redis.call('XPENDING', KEYS[1], ARGV[1], ARGV[2], ARGV[2], 1)
if #p == 0 or p[1][2] ~= ARGV[3] then return 0 end
redis.call('XADD', KEYS[2], '*', unpack(ARGV, 4))
redis.call('XACK', KEYS[1], ARGV[1], ARGV[2])
return redis.call('XDEL', KEYS[1], ARGV[2])
"""


@dataclass(frozen=True, slots=True)
class Entry:
    project_id: int
    type: str
    event_id: str
    received_ms: int
    ip: str
    payload: bytes
    filename: str = ""
    stream_id: str = ""
    original_id: str = ""

    @property
    def delivery_id(self) -> str:
        return self.original_id or self.stream_id

    def fields(self) -> dict[str, str | int | bytes]:
        return {
            "pid": self.project_id,
            "t": self.type,
            "eid": self.event_id,
            "rcv": self.received_ms,
            "ip": self.ip,
            "d": self.payload,
            "fn": self.filename,
        }

    @classmethod
    def from_stream(cls, identifier: bytes, fields: dict[bytes, bytes]) -> "Entry":
        return cls(
            project_id=int(fields[b"pid"]),
            type=fields[b"t"].decode(),
            event_id=fields[b"eid"].decode(),
            received_ms=int(fields[b"rcv"]),
            ip=fields[b"ip"].decode(),
            payload=fields[b"d"],
            filename=fields.get(b"fn", b"").decode(),
            stream_id=identifier.decode(),
            original_id=fields.get(b"origin", b"").decode(),
        )


class BufferFullError(Exception):
    pass


class EventBuffer(Protocol):
    async def put(self, entries: list[Entry]) -> bool: ...

    async def take(self, max_items: int, max_wait: int) -> list[Entry]: ...

    async def reclaim(self, count: int, max_deliveries: int) -> list[Entry]: ...

    async def ack(self, entries: list[Entry]) -> None: ...

    async def dead(self, entry: Entry, error: str, attempts: int = 1) -> None: ...

    async def stats(self) -> dict[str, int]: ...


class ValkeyStreamBuffer:
    def __init__(self, redis: Redis, consumer: str, watermark: int) -> None:
        self._redis = redis
        self._consumer = consumer
        self._watermark = watermark
        self._claim_cursor = "0-0"

    async def initialize(self) -> None:
        try:
            await self._redis.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def put(self, entries: list[Entry]) -> bool:
        if not entries:
            return True

        first = entries[0]
        key = f"dedup:ingest:{first.project_id}:{first.event_id}"
        if not any(entry.type == "event" for entry in entries):
            digest = hashlib.sha256()
            for entry in entries:
                digest.update(f"{entry.type}:{len(entry.payload)}:".encode())
                if entry.type == "attachment":
                    filename = entry.filename.encode()
                    digest.update(f"{len(filename)}:".encode())
                    digest.update(filename)
                digest.update(entry.payload)
            key = f"{key}:{digest.hexdigest()}"

        args: list[str | int | bytes] = [len(entries), self._watermark]
        for entry in entries:
            for field, value in entry.fields().items():
                args.extend((field, value))

        result = int(await self._redis.eval(ENQUEUE, 2, STREAM, key, *args))
        if result == -1:
            raise BufferFullError()
        return bool(result)

    async def take(self, max_items: int, max_wait: int) -> list[Entry]:
        streams = cast(
            "list[tuple[str, list[tuple[bytes, dict[bytes, bytes]]]]]",
            await self._redis.xreadgroup(
                GROUP,
                self._consumer,
                {STREAM: ">"},
                count=max_items,
                block=max(1, max_wait),
            ),
        )
        entries: list[Entry] = []
        for _, items in streams:
            for identifier, fields in items:
                entries.append(Entry.from_stream(identifier, fields))
        return entries

    async def reclaim(self, count: int, max_deliveries: int) -> list[Entry]:
        result = await self._redis.xautoclaim(
            STREAM,
            GROUP,
            self._consumer,
            60000,
            self._claim_cursor,
            count=count,
        )
        self._claim_cursor = cast("str", result[0])
        raw_entries = cast("list[tuple[bytes, dict[bytes, bytes]]]", result[1])
        if not raw_entries:
            return []

        async with self._redis.pipeline(transaction=False) as pipe:
            for identifier, _ in raw_entries:
                message_id = identifier.decode()
                pipe.xpending_range(STREAM, GROUP, min=message_id, max=message_id, count=1)
            statuses = await pipe.execute()
        attempts = {
            row["message_id"].decode(): int(row["times_delivered"])
            for status in statuses
            for row in status
            if row["consumer"].decode() == self._consumer
        }
        entries: list[Entry] = []
        for identifier, fields in raw_entries:
            entry = Entry.from_stream(identifier, fields)
            delivered = attempts.get(entry.stream_id)
            if delivered is None:
                continue
            if delivered > max_deliveries:
                await self.dead(entry, "max deliveries", delivered)
            else:
                entries.append(entry)
        return entries

    async def ack(self, entries: list[Entry]) -> None:
        if not entries:
            return
        ids = [entry.stream_id for entry in entries]
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.xack(STREAM, GROUP, *ids)
            pipe.xdel(STREAM, *ids)
            await pipe.execute()

    async def dead(self, entry: Entry, error: str, attempts: int = 1) -> None:
        payload = entry.fields() | {
            "error": error[:500],
            "attempts": attempts,
            "origin": entry.delivery_id,
        }
        arguments: list[str | int | bytes] = [GROUP, entry.stream_id, self._consumer]
        for field, value in payload.items():
            arguments.extend((field, value))
        await self._redis.eval(MOVE_TO_DEAD, 2, STREAM, DEAD, *arguments)

    async def stats(self) -> dict[str, int]:
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.xlen(STREAM)
            pipe.xpending(STREAM, GROUP)
            pipe.xlen(DEAD)
            length, pending, dead = await pipe.execute()

        oldest = cast(
            "list[tuple[bytes, dict[bytes, bytes]]]",
            await self._redis.xrange(STREAM, count=1),
        )
        lag_ms = 0
        if oldest:
            timestamp = oldest[0][0].split(b"-")[0]
            lag_ms = max(0, int(time.time() * 1000) - int(timestamp))
        pending_count = int(pending["pending"]) if isinstance(pending, dict) else 0
        return {
            "length": int(length),
            "pending": pending_count,
            "lag_ms": lag_ms,
            "dead": int(dead),
        }


class InMemoryBuffer:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[Entry] = asyncio.Queue()
        self._ids: set[tuple[int, str]] = set()

    async def put(self, entries: list[Entry]) -> bool:
        if not entries:
            return True
        key = (entries[0].project_id, entries[0].event_id)
        if key in self._ids:
            return False
        self._ids.add(key)
        for entry in entries:
            self._queue.put_nowait(entry)
        return True

    async def take(self, max_items: int, max_wait: int) -> list[Entry]:
        try:
            entries = [await asyncio.wait_for(self._queue.get(), max_wait / 1000)]
        except TimeoutError:
            return []
        while len(entries) < max_items and not self._queue.empty():
            entries.append(self._queue.get_nowait())
        return entries

    async def ack(self, entries: list[Entry]) -> None:
        for _ in entries:
            self._queue.task_done()

    async def stats(self) -> dict[str, int]:
        return {"length": self._queue.qsize()}
