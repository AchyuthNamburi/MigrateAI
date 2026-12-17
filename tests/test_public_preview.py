import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest

from migrate_ai.api import OPERATIONS, PREFIX, create_app
from migrate_ai.public_preview import COOKIE, PREVIEW_GLOBAL_IMPORTS, PublicPreview
from migrate_ai.repository.archive import Member, validate_preview_archive, write_archive
from migrate_ai.repository.github import GitHubSnapshots, RepositoryError
from migrate_ai.repository.jobs import RepositoryJobs
from migrate_ai.repository.operations import OperationQueue
from migrate_ai.repository.worker import MigrationWorker

HOST = "migration-preview.example.test"
ORIGIN = f"https://{HOST}"
HEADERS = {"Origin": ORIGIN}
EXAMPLE = {"kind": "example", "migration_id": "pydantic-v1-to-v2"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def browser(app) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        page = await client.get("/")
        assert page.status_code == 200
        assert "HttpOnly" in page.headers["set-cookie"] and "Secure" in page.headers["set-cookie"]
        assert page.headers["cache-control"] == "no-store"
        yield client


@pytest.mark.anyio
async def test_two_browser_sessions_cannot_read_approve_cancel_or_download_each_others_work(
    tmp_path,
):
    database = tmp_path / "preview.sqlite3"
    app = create_app(database, embedded_worker=False, preview=PublicPreview(HOST, b"a" * 32))
    jobs = RepositoryJobs(database, public_preview=True)
    queue = OperationQueue(database, public_preview=True)
    worker = MigrationWorker(queue, jobs, GitHubSnapshots())

    async with browser(app) as owner, browser(app) as stranger:
        queued = await owner.post(OPERATIONS, headers=HEADERS, json=EXAMPLE)
        assert queued.status_code == 202
        pending = queued.headers["location"]
        assert (await stranger.get(pending)).status_code == 404
        assert (await stranger.post(f"{pending}/cancel", headers=HEADERS)).status_code == 404
        assert (await stranger.get(OPERATIONS)).json() == []
        assert worker.run_one()

        job_id = (await owner.get(pending)).json()["job_id"]
        job_url = f"{PREFIX}/{job_id}"
        job = (await owner.get(job_url)).json()
        approval = {"kind": "export", "job_id": job_id, "plan_digest": job["plan_digest"]}
        assert (await stranger.get(job_url)).status_code == 404
        assert (await stranger.get(PREFIX)).json()["jobs"] == []
        assert (await stranger.post(OPERATIONS, headers=HEADERS, json=approval)).status_code == 404
        exported = await owner.post(OPERATIONS, headers=HEADERS, json=approval)
        assert exported.status_code == 202
        assert worker.run_one()
        assert (await owner.get(f"{job_url}/archive")).content.startswith(b"PK")
        assert (await stranger.get(f"{job_url}/archive")).status_code == 404


@pytest.mark.anyio
async def test_public_profile_requires_same_origin_and_signed_session_and_queues_only(tmp_path):
    settings = PublicPreview(HOST, b"a" * 32)
    app = create_app(tmp_path / "preview.sqlite3", embedded_worker=False, preview=settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        assert (await client.post(OPERATIONS, headers=HEADERS, json=EXAMPLE)).status_code == 401
        assert (
            await client.get("/", headers={"Host": "different.example.test"})
        ).status_code == 400
    async with browser(app) as visitor:
        assert (
            await visitor.post(
                OPERATIONS, headers={"Origin": "https://different.example.test"}, json=EXAMPLE
            )
        ).status_code == 403
        assert (await visitor.post(OPERATIONS, json=EXAMPLE)).status_code == 403
        assert (
            await visitor.post(OPERATIONS, headers=HEADERS, json=EXAMPLE | {"ai_review": True})
        ).status_code == 403
        assert (await visitor.post(f"{PREFIX}/example", headers=HEADERS)).status_code == 404
        assert (await visitor.get("/docs")).status_code == 404
    cookie = settings.issue_cookie()
    forged = cookie[:-1] + ("0" if cookie[-1] != "0" else "1")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        assert (
            await client.post(
                OPERATIONS, headers=HEADERS | {"Cookie": f"{COOKIE}={forged}"}, json=EXAMPLE
            )
        ).status_code == 401


def test_preview_rejects_expanded_archives_before_extraction(monkeypatch):
    monkeypatch.setattr("migrate_ai.repository.archive.PREVIEW_EXPANDED_BYTES", 16)
    raw = write_archive("example", {"one.py": Member(b"x" * 17)}, {})
    with pytest.raises(RepositoryError, match="uncompressed size limit"):
        validate_preview_archive(raw)


def test_shared_github_budget_and_browser_pending_limit(tmp_path):
    queue = OperationQueue(tmp_path / "preview.sqlite3", public_preview=True)
    for _ in range(2):
        queue.enqueue("example", {"migration_id": "pydantic-v1-to-v2"}, owner="visitor")
    with pytest.raises(RepositoryError, match="pending operation"):
        queue.enqueue("example", {"migration_id": "pydantic-v1-to-v2"}, owner="visitor")
    lease = queue.claim()
    assert lease and lease.owner == "visitor"
    for _ in range(PREVIEW_GLOBAL_IMPORTS):
        queue.reserve_github_attempt(lease)
    with pytest.raises(RepositoryError, match="shared free GitHub import limit"):
        queue.reserve_github_attempt(lease)


def test_additive_owner_migration_keeps_legacy_operations_local(tmp_path):
    database = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.executescript("""
            CREATE TABLE migration_operations (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL,
                deduplication TEXT UNIQUE, created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL,
                available_at DOUBLE PRECISION NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
                lease_token TEXT, lease_until DOUBLE PRECISION, snapshot BYTEA, snapshot_metadata TEXT,
                job_id TEXT, error_code TEXT, error_message TEXT
            );
            INSERT INTO migration_operations (id, kind, state, payload, created_at, updated_at, available_at)
            VALUES ('legacy', 'example', 'queued', '{}', 1, 1, 1);
        """)

    preview = OperationQueue(database, public_preview=True)
    assert preview.claim() is None
    assert preview.recent(owner="visitor") == []
    local = OperationQueue(database)
    assert local.get("legacy")["state"] == "queued"
    assert local.claim().id == "legacy"
