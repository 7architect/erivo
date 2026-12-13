import argparse
import asyncio
import re
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
from typing import Any, cast

import boto3
from sqlalchemy import select

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.events.models import Attachment
from erivo.domains.events.storage import LocalStorage, S3Storage

OBJECT_KEY = re.compile(r"attachments/[0-9]+/[a-f0-9]{32}/(?:[0-9]+-[0-9]+/)?[a-f0-9]{64}")


def local_keys(root: Path, cutoff: datetime) -> Iterator[str]:
    root = root.resolve()
    for path in (root / "attachments").rglob("*"):
        if path.is_file() and path.resolve() == path and path.stat().st_mtime < cutoff.timestamp():
            yield path.relative_to(root).as_posix()


def bucket_keys(settings: Settings, cutoff: datetime) -> Iterator[str]:
    client = boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
    )
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=settings.S3_BUCKET, Prefix="attachments/"):
        for obj in cast("dict[str,Any]", page).get("Contents", []):
            if obj["LastModified"] < cutoff:
                yield obj["Key"]


async def collect(database: Database, settings: Settings, *, apply: bool = False) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=1)
    if settings.FILE_STORAGE == "local":
        storage = LocalStorage(settings.FILE_STORAGE_PATH)
        candidates = local_keys(Path(settings.FILE_STORAGE_PATH), cutoff)
    else:
        storage = S3Storage(settings)
        candidates = bucket_keys(settings, cutoff)
    batches = batched((key for key in candidates if OBJECT_KEY.fullmatch(key)), 500, strict=False)
    count = 0
    while batch := await asyncio.to_thread(next, batches, None):
        async with database.session() as session:
            query = select(Attachment.storage_key).where(Attachment.storage_key.in_(batch))
            referenced = set(await session.scalars(query))
        for key in batch:
            if key not in referenced:
                if apply:
                    await storage.delete(key)
                count += 1
    return count


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Find unreferenced attachments older than 24 hours"
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Delete orphaned files in this instance's dedicated storage",
    )
    args = parser.parse_args()
    settings = Settings()
    database = Database(settings)
    try:
        count = await collect(database, settings, apply=args.apply)
        sys.stdout.write(
            f"{count} orphan attachments {'deleted' if args.apply else 'found (dry run)'}\n"
        )
    finally:
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
