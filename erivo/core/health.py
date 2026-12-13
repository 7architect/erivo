import asyncio
import logging
import time
from collections.abc import Sequence
from pathlib import Path

from redis.asyncio import Redis
from sqlalchemy import text

from erivo.core.db import Database

HEARTBEAT = Path.home() / ".erivo-heartbeat"


async def report_health(
    tasks: Sequence[asyncio.Task[None]],
    database: Database,
    redis: Redis,
) -> None:
    while not any(task.done() for task in tasks):
        try:
            async with asyncio.timeout(5):
                await redis.ping()
                async with database.session() as session:
                    await session.execute(text("SELECT 1"))
                await asyncio.to_thread(HEARTBEAT.touch)
        except Exception:
            logging.getLogger(__name__).exception("background_health_check_failed")
        await asyncio.sleep(10)
    logging.getLogger(__name__).error("background_task_exited")


def healthy(path: Path = HEARTBEAT) -> bool:
    try:
        return 0 <= time.time() - path.stat().st_mtime < 35
    except OSError:
        return False


if __name__ == "__main__":
    raise SystemExit(0 if healthy() else 1)
