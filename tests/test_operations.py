import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import time

import httpx
import pytest

from migrate_ai.agents.checkpoints import CHECKPOINT_ENV, setup_postgres
from migrate_ai.api import OPERATIONS, PREFIX, create_app
from migrate_ai.domain import sha256
from migrate_ai.repository.database import DATABASE_ENV
from migrate_ai.repository.github import GitHubSnapshots, RepositoryError
from migrate_ai.repository.jobs import RepositoryJobs
from migrate_ai.repository.operations import LEASE_SECONDS, MAX_PENDING, LeaseLost, OperationQueue
from migrate_ai.repository.planning import example_snapshot
from migrate_ai.repository.worker import MigrationWorker

EXAMPLE = {"migration_id": "pydantic-v1-to-v2", "ai_review": False}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_background_import_and_approval_survive_app_restart(tmp_path):
    database = tmp_path / "jobs.db"
    app = create_app(database, allowed_hosts=("testserver",), embedded_worker=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        queued = await client.post(OPERATIONS, json={"kind": "example", **EXAMPLE})
        assert queued.status_code == 202
        assert queued.json()["state"] == "queued"
        location = queued.headers["location"]

    jobs = RepositoryJobs(database)
    worker = MigrationWorker(OperationQueue(database), jobs, GitHubSnapshots())
    assert worker.run_one()
    restarted = create_app(database, allowed_hosts=("testserver",), embedded_worker=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=restarted), base_url="http://testserver"
    ) as client:
        result = (await client.get(location)).json()
        assert result["state"] == "succeeded"
        item = f"{PREFIX}/{result['job_id']}"
        job = (await client.get(item)).json()
        assert job["state"] == "review"
        assert (await client.get(f"{item}/archive")).status_code == 409
        approval = {"kind": "export", "job_id": job["id"], "plan_digest": job["plan_digest"]}
        export = await client.post(OPERATIONS, json=approval)
        assert export.status_code == 202
        duplicate = await client.post(OPERATIONS, json=approval)
        assert duplicate.json()["id"] == export.json()["id"]
        assert worker.run_one()
        assert (await client.get(export.headers["location"])).json()["state"] == "succeeded"
        assert (await client.get(f"{item}/archive")).content.startswith(b"PK")
        assert worker.run_one() is False


def test_expired_worker_cannot_publish_and_replacement_uses_pinned_snapshot(tmp_path):
    tick = [time()]
    database = tmp_path / "jobs.db"
    queue = OperationQueue(database, clock=lambda: tick[0])
    jobs = RepositoryJobs(database)
    request = queue.enqueue(
        "import", EXAMPLE | {"repository_url": "https://github.com/demo/repo", "ref": "main"}
    )
    old = queue.claim()
    pinned = example_snapshot()
    queue.pin_snapshot(old, pinned)
    metadata = {
        "id": old.id,
        "created_at": old.created_at,
        "repository": pinned.repository,
        "ref": pinned.ref,
        "commit": pinned.commit,
        "source_sha256": sha256(pinned.archive),
        "verification": "static_only",
    }
    prior = jobs.agents.plan(pinned, metadata, EXAMPLE["migration_id"], False)
    tick[0] += LEASE_SECONDS + 1
    with jobs._connection() as connection, pytest.raises(LeaseLost):
        queue.finish(connection, old, old.id)

    def unexpected(_request):
        pytest.fail("Resuming a pinned import made another GitHub request")

    worker = MigrationWorker(
        OperationQueue(database, clock=lambda: tick[0]),
        jobs,
        GitHubSnapshots(httpx.MockTransport(unexpected)),
    )
    assert worker.run_one()
    result = queue.get(request["id"])
    assert result["state"] == "succeeded"
    assert result["attempt"] == 2
    assert jobs.get(result["job_id"])["plan_digest"] == prior["plan_digest"]


def test_cancelled_lease_cannot_publish_repository_job(tmp_path):
    database = tmp_path / "jobs.db"
    queue = OperationQueue(database)
    jobs = RepositoryJobs(database)
    request = queue.enqueue("example", EXAMPLE)
    lease = queue.claim()
    assert queue.cancel(request["id"])["state"] == "cancelled"
    with pytest.raises(LeaseLost):
        jobs.create(
            example_snapshot(),
            identity=(lease.id, lease.created_at),
            on_publish=lambda connection: queue.finish(connection, lease, lease.id),
        )
    assert jobs.list() == []
    assert queue.get(lease.id)["job_id"] is None


def test_failed_work_retries_only_after_backoff_and_within_attempt_limit(tmp_path):
    tick = [1700000000.0]
    queue = OperationQueue(tmp_path / "jobs.db", clock=lambda: tick[0])
    pending = queue.enqueue("example", EXAMPLE)
    for attempt in (1, 2, 3):
        lease = queue.claim()
        assert lease.attempt == attempt
        queue.fail(lease, RepositoryError("github_rate_limit", "Rate limited", 429), 65)
        tick[0] += 64
        assert queue.claim() is None
        tick[0] += 1
    assert queue.get(pending["id"])["state"] == "failed"
    assert queue.claim() is None


def test_concurrent_claims_and_queue_capacity(tmp_path):
    queue = OperationQueue(Path(tmp_path) / "jobs.db")
    for _ in range(MAX_PENDING):
        queue.enqueue("example", EXAMPLE)
    with pytest.raises(RepositoryError, match="queue is full"):
        queue.enqueue("example", EXAMPLE)
    with ThreadPoolExecutor(max_workers=4) as pool:
        found = list(pool.map(lambda _: queue.claim(), range(MAX_PENDING + 2)))
    claims = [lease.id for lease in found if lease is not None]
    assert len(claims) == len(set(claims)) == MAX_PENDING


def test_postgres_delivers_distinct_jobs_to_concurrent_workers(tmp_path, monkeypatch):
    dsn = os.environ.get("MIGRATE_AI_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set MIGRATE_AI_TEST_POSTGRES_DSN to a disposable PostgreSQL database")
    monkeypatch.setenv(CHECKPOINT_ENV, dsn)
    monkeypatch.setenv(DATABASE_ENV, dsn)
    setup_postgres()
    database = tmp_path / "not-created.sqlite3"
    queue = OperationQueue(database)
    tasks = [queue.enqueue("example", EXAMPLE) for _ in range(2)]
    workers = [
        MigrationWorker(OperationQueue(database), RepositoryJobs(database), GitHubSnapshots())
        for _ in tasks
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(lambda worker: worker.run_one(), workers))
    completed = [queue.get(task["id"]) for task in tasks]
    assert all(task["state"] == "succeeded" and task["attempt"] == 1 for task in completed)
    assert len({task["job_id"] for task in completed}) == 2
    assert not database.exists()
