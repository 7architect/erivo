"""Run inside the archived v0.1.0 source tree to exercise its actual storage format."""

import asyncio
import time

from erivo.core.container import create_container
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.events.partitions import PartitionManager
from erivo.domains.identity.service import IdentityService
from erivo.domains.ingest.buffer import Entry
from erivo.domains.pipeline.service import IngestPipelineService
from erivo.models import Organization, Project
from erivo.runners.migrate import main as migrate


async def seed():
    settings = Settings()
    container = create_container(settings)
    try:
        db = await container.get(Database)
        await PartitionManager(db, settings).maintain()
        identity = await container.get(IdentityService)
        await identity.create_user("owner@example.org", "upgrade-test", is_superuser=True)
        async with db.transaction() as session:
            org = Organization(name="Demo", slug="demo")
            session.add(org)
            await session.flush()
            project = Project(organization_id=org.id, name="App", slug="app", retention_days=42)
            session.add(project)

        pipeline = await container.get(IngestPipelineService)
        now = int(time.time() * 1000)
        event_id = "a" * 32
        await pipeline.persist_batch(
            [
                Entry(project.id, "event", event_id, now, "", b'{"message":"legacy error"}'),
                Entry(project.id, "attachment", event_id, now, "", b"legacy", "log", f"{now}-1"),
            ]
        )
    finally:
        await container.close()


if __name__ == "__main__":
    migrate()
    asyncio.run(seed())
