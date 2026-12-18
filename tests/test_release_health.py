from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.service import IdentityService
from erivo.domains.telemetry.models import Session, SessionAggregate
from erivo.runners.api import create_app


async def test_release_detail_health_is_scoped_to_one_linked_project(tmp_path):
    app = create_app(
        Settings(
            DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'erivo.db'}",
            VALKEY_URL="",
            SERVER_ROLE="api",
            FILE_STORAGE_PATH=str(tmp_path),
        )
    )
    release_list = "/api/0/organizations/demo/releases/"
    async with app.router.lifespan_context(app):
        database = await app.state.container.get(Database)
        await database.create_schema()
        identity = await app.state.container.get(IdentityService)
        for email in ("owner@example.com", "outsider@example.com"):
            await identity.create_user(email, "secure-password")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

            async def login(email):
                response = await client.post(
                    "/api/0/auth/login/", json={"email": email, "password": "secure-password"}
                )
                assert response.status_code == 200, response.text
                client.headers["Authorization"] = "Bearer " + response.json()["token"]

            await login("outsider@example.com")
            foreign_org = await client.post(
                "/api/0/organizations/", json={"name": "Other", "slug": "other"}
            )
            assert foreign_org.status_code == 201, foreign_org.text
            foreign_project = await client.post(
                "/api/0/organizations/other/projects/", json={"name": "Foreign", "slug": "foreign"}
            )
            assert foreign_project.status_code == 201, foreign_project.text

            await login("owner@example.com")
            organization = await client.post(
                "/api/0/organizations/", json={"name": "Demo", "slug": "demo"}
            )
            assert organization.status_code == 201, organization.text
            projects = {"foreign": foreign_project.json()["id"]}
            for slug in ("app", "worker", "empty", "unlinked"):
                project = await client.post(
                    "/api/0/organizations/demo/projects/", json={"name": slug, "slug": slug}
                )
                assert project.status_code == 201, project.text
                projects[slug] = project.json()["id"]
            created = await client.post(
                release_list, json={"version": "v1", "projects": ["app", "worker", "empty"]}
            )
            assert created.status_code == 201, created.text
            assert "health" not in created.json()

            rows = [
                ("app", "v1", "ok", "alice", 0),
                ("app", "v1", "crashed", "alice", 3),
                ("app", "v1", "crashed", "alice", 1),
                ("app", "v1", "abnormal", "bob", 2),
                ("app", "v1", "exited", "", 1),
                ("app", "v1", "crashed", None, 1),
                ("app", "v1", "unknown", "exclude", 90),
                ("app", "v2", "crashed", "exclude", 90),
                ("worker", "v1", "crashed", None, 4),
                ("unlinked", "v1", "crashed", "exclude", 90),
                ("foreign", "v1", "crashed", "exclude", 90),
            ]
            now = datetime.now(UTC)
            async with database.transaction() as session:
                for i, (slug, release, status, did, errors) in enumerate(rows):
                    sid = str(i)
                    session.add(
                        Session(
                            project_id=projects[slug],
                            sid=sid,
                            started_at=now,
                            status=status,
                            did=did,
                            errors=errors,
                            release=release,
                            payload={"sid": sid},
                        )
                    )
                # Legacy ingestion could store an aggregate payload with a generated SID.
                session.add(
                    Session(
                        project_id=projects["app"],
                        sid="generated",
                        started_at=now,
                        status="ok",
                        did="exclude",
                        errors=90,
                        release="v1",
                        payload={"aggregates": [{"exited": 90, "crashed": 10}]},
                    )
                )

            detail = release_list + "v1/"
            response = await client.get(detail)
            assert response.status_code == 200, response.text
            assert response.json() == {**created.json(), "health": None}

            app_health = {
                "sessions": 6,
                "users": 2,
                "errors": 8,
                "aggregateSessions": 0,
                "aggregateCrashed": 0,
                "crashFreeSessions": pytest.approx(50),
                "crashFreeUsers": pytest.approx(50),
            }
            response = await client.get(detail, params={"project": "app"})
            assert response.status_code == 200, response.text
            assert response.json()["health"] == app_health

            # The same counts in the new table contribute once, only to the aggregate fields.
            async with database.transaction() as session:
                session.add(
                    SessionAggregate(
                        project_id=projects["app"],
                        release="v1",
                        started_at=now,
                        received_at=now,
                        exited=90,
                        errored=0,
                        abnormal=0,
                        unhandled=0,
                        crashed=10,
                    )
                )
            response = await client.get(detail, params={"project": "app"})
            assert response.status_code == 200, response.text
            assert response.json()["health"] == {
                **app_health,
                "aggregateSessions": 100,
                "aggregateCrashed": 10,
            }
            for slug, count, errors, rate in (("worker", 1, 4, 0), ("empty", 0, 0, None)):
                response = await client.get(detail, params={"project": slug})
                assert response.status_code == 200, response.text
                assert response.json()["health"] == {
                    "sessions": count,
                    "users": 0,
                    "errors": errors,
                    "aggregateSessions": 0,
                    "aggregateCrashed": 0,
                    "crashFreeSessions": rate,
                    "crashFreeUsers": None,
                }
            for slug in ("unlinked", "foreign", "missing"):
                assert (await client.get(detail, params={"project": slug})).status_code == 404
            listed = await client.get(release_list)
            assert listed.status_code == 200, listed.text
            assert listed.json() == [created.json()]

            await login("outsider@example.com")
            assert (await client.get(detail, params={"project": "app"})).status_code == 403
