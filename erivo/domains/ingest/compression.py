import asyncio
import io
import zlib

import brotli
import zstandard
from starlette.requests import Request

from erivo.domains.ingest.envelope import EnvelopeError, TooLargeError


def decompress(data: bytes, encoding: str, limit: int) -> bytes:
    if encoding in ("identity", ""):
        result = data
    elif encoding in ("gzip", "deflate"):
        obj = zlib.decompressobj(31 if encoding == "gzip" else zlib.MAX_WBITS)
        result = obj.decompress(data, limit + 1)
        if obj.unconsumed_tail or len(result) > limit:
            raise TooLargeError("decoded body too large")
        if not obj.eof:
            raise EnvelopeError("truncated compressed body")
    elif encoding == "zstd":
        with zstandard.ZstdDecompressor(max_window_size=32768).stream_reader(
            io.BytesIO(data)
        ) as reader:
            result = reader.read(limit + 1)
    elif encoding == "br":
        obj = brotli.Decompressor()
        output = bytearray()
        for offset in range(0, len(data), 1024):
            output.extend(obj.process(data[offset : offset + 1024]))
            if len(output) > limit:
                raise TooLargeError("decoded body too large")
        if not obj.is_finished():
            raise EnvelopeError("truncated brotli body")
        result = bytes(output)
    else:
        raise EnvelopeError("unsupported content encoding")

    if len(result) > limit:
        raise TooLargeError("decoded body too large")
    return result


async def read_body(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise TooLargeError("request too large")
    encoding = request.headers.get("content-encoding", "identity").lower()
    if encoding in ("identity", ""):
        return bytes(data)
    try:
        return await asyncio.to_thread(decompress, bytes(data), encoding, limit)
    except (zlib.error, brotli.error, zstandard.ZstdError) as exc:
        raise EnvelopeError("invalid compression") from exc
