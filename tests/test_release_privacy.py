import io
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import orjson
import pytest
from httpx import ASGITransport, AsyncClient

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.service import IdentityService
from erivo.domains.ingest.buffer import Entry
from erivo.domains.organizations.models import Membership
from erivo.domains.pipeline.normalize import normalize
from erivo.domains.pipeline.repository import PipelineRepository
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.releases.native import NativeSymbolicationService
from erivo.domains.releases.repository import ReleaseRepository
from erivo.domains.releases.schemas import AssembleInput
from erivo.domains.releases.service import ReleaseService, checksum
from erivo.domains.teams.models import PrivateProject
from erivo.runners.api import create_app
from examples.sdk_wire import breakpad

RELEASES = "/api/0/organizations/main/releases/"
VERSION = "v1.2"
DEBUG_ID = "cf12f380-a10f-43d9-a9d5-daf89b406442"
NOW = datetime(2026, 1, 1, tzinfo=UTC)


class MemoryStorage:
    def __init__(self):
        self.blobs = {}

    async def put(self, key, data):
        self.blobs[key] = data

    async def get(self, key):
        return self.blobs[key]


@pytest.fixture
async def release_privacy(tmp_path):
    settings = Settings(LITE_DATA_DIR=tmp_path, SERVER_ROLE="api")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        database = await app.state.container.get(Database)
        await database.create_schema()
        identity = await app.state.container.get(IdentityService)
        owner = await identity.create_user("owner@example.com", "secure-password")
        member = await identity.create_user("member@example.com", "secure-password")
        owner_token = await identity.issue_token(owner.id, "owner", ["*"])
        member_token = await identity.issue_token(member.id, "member", ["project:read"])
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            client.headers["Authorization"] = f"Bearer {owner_token.token}"
            org = await client.post("/api/0/organizations/", json={"name": "Main", "slug": "main"})
            assert org.status_code == 201, org.text
            org_id = org.json()["id"]
            projects = {}
            for slug in ("public", "secret"):
                project = await client.post(
                    "/api/0/organizations/main/projects/", json={"name": slug, "slug": slug}
                )
                assert project.status_code == 201, project.text
                projects[slug] = project.json()["id"]
            async with database.transaction() as session:
                session.add_all(
                    [
                        Membership(organization_id=org_id, user_id=member.id, role="member"),
                        PrivateProject(project_id=projects["secret"]),
                    ]
                )
            client.headers["Authorization"] = f"Bearer {member_token.token}"
            storage = MemoryStorage()
            yield (
                database,
                client,
                projects,
                org_id,
                await identity.authenticate(owner_token.token),
                ReleaseService(database, storage),
                Symbolicator(database, storage, settings),
            )


def sourcemap(line):
    return orjson.dumps(
        {
            "version": 3,
            "sources": ["original.ts"],
            "sourcesContent": [line],
            "mappings": "AAAA",
            "names": [],
            "debug_id": DEBUG_ID,
        }
    )


def event(project_id, version, debug_id=DEBUG_ID):
    payload = {
        "platform": "javascript",
        "exception": {
            "values": [
                {
                    "type": "Error",
                    "stacktrace": {
                        "frames": [
                            {"filename": "app.js", "lineno": 1, "colno": 1},
                        ]
                    },
                }
            ]
        },
        "debug_meta": {"images": [{"code_file": "app.js", "debug_id": debug_id}]},
    }
    if version is not None:
        payload["release"] = version
    return Entry(
        project_id, "event", uuid4().hex, int(NOW.timestamp() * 1000), "", orjson.dumps(payload)
    )


async def ingest_release_link(database, entry):
    async with database.transaction() as session:
        project = await session.get(Project, entry.project_id)
        assert project is not None
        await PipelineRepository(session).persist_releases_outcomes(
            [normalize(entry)], {project.id: project}
        )


async def assemble(service, owner, project, version, line):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("manifest.json", orjson.dumps({"files": {"app.js.map": {}}}))
        bundle.writestr("app.js.map", sourcemap(line))
    raw = archive.getvalue()
    sha = checksum(raw)
    await service.upload_chunks(owner, "main", [(sha, raw)])
    body = AssembleInput(checksum=sha, chunks=[sha], projects=[project], version=version)
    assert await service.assemble(owner, "main", body) == {"state": "ok", "missingChunks": []}
    return body


async def test_breakpad_cache_is_scoped_to_the_uploaded_project(release_privacy):
    database, _, projects, _, owner, _, _ = release_privacy
    storage = MemoryStorage()
    files = NativeSymbolicationService(database, storage)
    worker = Symbolicator(database, storage, Settings())
    for project, symbol in (("secret", "private"), ("public", "public"), ("public", "updated")):
        symbols, payload = breakpad(UUID(DEBUG_ID), symbol)
        [file] = await files.upload(owner, "main", project, symbols)
        assert (file.debug_id, file.arch, file.file_format) == (DEBUG_ID, "x86_64", "breakpad")
        entry = replace(event(projects[project], None), payload=orjson.dumps(payload))
        mapped = orjson.loads(await worker.symbolicate(entry))
        [frame] = mapped["exception"]["values"][0]["stacktrace"]["frames"]
        assert frame["filename"] == f"/src/{symbol}.cpp"
        assert frame["function"] == symbol
        assert frame["lineno"] == 42


async def test_maps_direct_and_list_exception_stacks(release_privacy):
    _, _, projects, _, owner, service, worker = release_privacy
    await assemble(service, owner, "public", VERSION, "PUBLIC-LINE")
    entry = event(projects["public"], VERSION)
    data = orjson.loads(entry.payload)
    data["exception"] = data["exception"]["values"]
    data["stacktrace"] = {"frames": [None, {"filename": "app.js", "lineno": 1}]}
    result = orjson.loads(await worker.symbolicate(replace(entry, payload=orjson.dumps(data))))
    assert result["exception"][0]["stacktrace"]["frames"][0]["context_line"] == "PUBLIC-LINE"
    assert result["stacktrace"]["frames"][1]["context_line"] == "PUBLIC-LINE"


@pytest.mark.parametrize("version", [None, VERSION])
async def test_private_artifact_bundle_uses_upload_scope_not_ingest(release_privacy, version):
    db, _, projects, _, owner, service, symbolicator = release_privacy
    body = await assemble(service, owner, "secret", version, "PRIVATE-LINE")
    # Retrying by checksum for a different project doesn't grant a new binding.
    assert await service.assemble(
        owner, "main", body.model_copy(update={"projects": ["public"]})
    ) == {
        "state": "ok",
        "missingChunks": [],
    }
    private = event(projects["secret"], version)
    mapped = await symbolicator.symbolicate(private)
    assert b"original.ts" in mapped and b"PRIVATE-LINE" in mapped

    for debug_id in ("different", DEBUG_ID):
        public = event(projects["public"], version, debug_id)
        if version:
            await ingest_release_link(db, public)
        assert await symbolicator.symbolicate(public) == public.payload


async def test_versioned_replacement_cannot_inherit_public_scope(release_privacy):
    db, _, projects, _, owner, service, symbolicator = release_privacy
    await assemble(service, owner, "public", VERSION, "PUBLIC-LINE")
    public = event(projects["public"], VERSION)
    assert b"PUBLIC-LINE" in await symbolicator.symbolicate(public)
    await assemble(service, owner, "secret", VERSION, "PRIVATE-LINE")
    await ingest_release_link(db, public)
    assert await symbolicator.symbolicate(public) == public.payload
    private = event(projects["secret"], VERSION)
    assert b"PRIVATE-LINE" in await symbolicator.symbolicate(private)


@pytest.mark.parametrize("version", [None, VERSION])
async def test_unscoped_legacy_maps_only_work_without_private_projects(release_privacy, version):
    db, _, projects, org_id, owner, service, symbolicator = release_privacy
    payload = sourcemap("LEGACY-LINE")
    sha = await service.store_blob(org_id, payload)
    public = event(projects["public"], version)
    if version:
        await ingest_release_link(db, public)
        # Even with a public release link, the single-file endpoint has no
        # project provenance and shouldn't derive it from ingest.
        await service.upload_file(
            owner, "main", version, data=payload, name="app.js.map", dist=None, headers={}
        )
    else:
        async with db.transaction() as session:
            await ReleaseRepository(session).upsert_file(
                org_id, None, DEBUG_ID, "app.js.map", "", sha, {}
            )
    assert await symbolicator.symbolicate(public) == public.payload
    async with db.transaction() as session:
        private = await session.get(PrivateProject, projects["secret"])
        await session.delete(private)
    assert b"LEGACY-LINE" in await symbolicator.symbolicate(public)


async def test_ingest_release_link_does_not_expose_ref_or_dates(release_privacy):
    db, client, projects, _, owner, service, _ = release_privacy
    await service.create(
        owner,
        "main",
        version=VERSION,
        projects=["secret"],
        ref="internal-branch",
        date_released=NOW,
    )
    url = f"{RELEASES}{VERSION}/"
    assert (await client.get(url)).status_code == 404
    assert (await client.get(RELEASES)).json() == []
    await ingest_release_link(db, event(projects["public"], VERSION))

    detail = await client.get(url, params={"project": "public"})
    assert detail.status_code == 200, detail.text
    assert detail.json()["health"]["sessions"] == 0
    rows = (await client.get(RELEASES)).json()
    assert len(rows) == 1
    for data in (detail.json(), rows[0]):
        assert [project["slug"] for project in data["projects"]] == ["public"]
        assert all(data[key] is None for key in ("ref", "dateCreated", "dateReleased"))

    async with db.transaction() as session:
        private = await session.get(PrivateProject, projects["secret"])
        await session.delete(private)
    data = (await client.get(url)).json()
    assert data["ref"] == "internal-branch"
    assert data["dateCreated"] is not None and data["dateReleased"] is not None


async def test_release_files_recheck_project_visibility_at_select(release_privacy, monkeypatch):
    _, client, _, _, owner, service, _ = release_privacy
    await service.create(
        owner, "main", version=VERSION, projects=["public"], ref=None, date_released=None
    )
    url = f"{RELEASES}{VERSION}/files/"
    empty = await client.get(url)
    assert empty.status_code == 200 and empty.json() == []

    await assemble(service, owner, "public", VERSION, "PUBLIC-LINE")
    public = await client.get(url)
    assert public.status_code == 200, public.text
    assert [file["sha1"] for file in public.json()] == [checksum(sourcemap("PUBLIC-LINE"))]

    read_files = ReleaseRepository.files

    async def commit_private_bundle_before_select(repository, *args, **kwargs):
        await assemble(service, owner, "secret", VERSION, "PRIVATE-LINE")
        return await read_files(repository, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(ReleaseRepository, "files", commit_private_bundle_before_select)
        racing_read = await client.get(url)
    assert racing_read.status_code == 404, racing_read.text
    assert (await client.get(url)).status_code == 404
    owner_files = await service.release_files(owner, "main", VERSION)
    assert checksum(sourcemap("PRIVATE-LINE")) in {file.sha1 for file in owner_files}
