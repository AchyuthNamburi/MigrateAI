import json
import os
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest

from migrate_ai.adapters.capabilities import DJANGO, PYDANTIC, REACT, REACT_TARGET, catalog
from migrate_ai.agents.checkpoints import CHECKPOINT_ENV, setup_postgres
from migrate_ai.agents.reviewer import FreeReviewer, ReviewFacts
from migrate_ai.repository.archive import Member, write_archive
from migrate_ai.repository.database import DATABASE_ENV
from migrate_ai.repository.github import RepositoryError, Snapshot
from migrate_ai.repository.jobs import RepositoryJobs
from migrate_ai.repository.planning import example_snapshot


def test_graph_pauses_and_resumes_after_app_restart(tmp_path):
    database = tmp_path / "jobs.db"
    snapshot = example_snapshot(REACT)
    initial = RepositoryJobs(database).create(snapshot)
    assert initial["engine"] == "langgraph-v1"
    assert initial["migration_id"] == REACT
    assert initial["agent_stages"] == ["discovery", "migration", "review"]
    assert initial["state"] == "review"
    restarted = RepositoryJobs(database)
    with pytest.raises(RepositoryError, match="match the plan"):
        restarted.export(initial["id"], "f" * 64)
    assert restarted.export(initial["id"], initial["plan_digest"])["state"] == "exported"
    filename, content = restarted.archive(initial["id"])
    assert filename == "react-counter-migrated.zip"
    with ZipFile(BytesIO(content)) as exported:
        manifest = json.loads(exported.read("react-counter-migrated/package.json"))
        assert manifest["dependencies"] == {"react": REACT_TARGET, "react-dom": REACT_TARGET}
        assert b'import { createRoot } from "react-dom/client"' in exported.read(
            "react-counter-migrated/src/main.jsx"
        )
        assert "react-counter-migrated/index.html" in exported.namelist()


def test_graph_completion_can_reconcile_before_application_write(tmp_path):
    database = tmp_path / "jobs.db"
    snapshot = example_snapshot()
    store = RepositoryJobs(database)
    job = store.create(snapshot)
    raw = store.agents.release(job["id"], snapshot, job["plan_digest"])
    assert store.get(job["id"])["state"] == "review"
    restarted = RepositoryJobs(database)
    restarted.export(job["id"], job["plan_digest"])
    assert restarted.archive(job["id"])[1] == raw


def test_mixed_repository_requires_an_explicit_path(tmp_path):
    files = {
        "package.json": Member(b'{"dependencies":{"react":"^18.3.1","react-dom":"^18.3.1"}}'),
        "requirements.txt": Member(b"pydantic==1.10.26\n"),
    }
    snapshot = Snapshot("demo/mixed", "main", "c" * 40, write_archive("mixed", files, {}))
    jobs = RepositoryJobs(tmp_path / "jobs.db")
    blocked = jobs.create(snapshot)
    assert blocked["state"] == "unsupported"
    assert "Select one migration path" in blocked["reason"]
    assert jobs.create(snapshot, PYDANTIC)["state"] == "review"
    assert jobs.create(snapshot, REACT)["state"] == "review"
    assert {path["id"] for path in catalog() if path["status"] == "static_preview"} == {
        DJANGO,
        PYDANTIC,
        REACT,
    }


@pytest.mark.parametrize("paid", [False, True])
def test_free_reviewer_exposes_only_structured_facts_and_checks_pricing(tmp_path, paid):
    requests = []
    model = "example/reviewer:free"

    def handler(request):
        requests.append(request)
        if request.method == "GET":
            assert "authorization" not in request.headers
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": model,
                            "supported_parameters": ["structured_outputs"],
                            "pricing": {
                                "prompt": "0.02" if paid else "0",
                                "completion": "0",
                                "request": "0",
                            },
                        }
                    ]
                },
            )
        payload = json.loads(request.content)
        facts = json.loads(payload["messages"][1]["content"].split(": ", 1)[1])
        assert (
            facts
            == ReviewFacts(
                migration=PYDANTIC, changed_files=2, source_edits=1, manual_review_notices=1
            ).model_dump()
        )
        assert payload["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}
        assert payload["provider"]["allow_fallbacks"] is False
        assert "tools" not in payload and "models" not in payload
        return httpx.Response(
            200,
            json={
                "model": model,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"checks":["run_regression_tests"]}'},
                    }
                ],
            },
        )

    reviewer = FreeReviewer("example-key", model, "example-provider", httpx.MockTransport(handler))
    jobs = RepositoryJobs(tmp_path / "jobs.db", reviewer)
    job = jobs.create(example_snapshot(), PYDANTIC, True)
    assert job["review"]["status"] == ("unavailable" if paid else "completed")
    assert len(requests) == (1 if paid else 2)
    assert jobs.export(job["id"], job["plan_digest"])["state"] == "exported"
    assert len(requests) == (1 if paid else 2)


def test_postgres_checkpoint_can_resume_in_a_new_app_instance(tmp_path, monkeypatch):
    dsn = os.environ.get("MIGRATE_AI_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set MIGRATE_AI_TEST_POSTGRES_DSN to a disposable PostgreSQL database")
    monkeypatch.setenv(CHECKPOINT_ENV, dsn)
    monkeypatch.setenv(DATABASE_ENV, dsn)
    setup_postgres()
    database = tmp_path / "jobs.db"
    job = RepositoryJobs(database).create(example_snapshot())
    restarted = RepositoryJobs(database)
    assert restarted.export(job["id"], job["plan_digest"])["state"] == "exported"
    assert restarted.archive(job["id"])[1].startswith(b"PK")
    assert restarted.list()[0]["id"] == job["id"]
    assert not database.exists()
    restarted.agents.forget([job["id"]])


def test_react_lockfiles_require_manual_review(tmp_path):
    files = {
        "package.json": Member(b'{"dependencies":{"react":"^18.3.1","react-dom":"^18.3.1"}}'),
        "package-lock.json": Member(b"{}"),
    }
    snapshot = Snapshot("demo/locked", "main", "e" * 40, write_archive("locked", files, {}))
    job = RepositoryJobs(tmp_path / "jobs.db").create(snapshot, REACT)
    assert job["state"] == "unsupported"
    assert job["changes"] == []
    assert "lockfile" in job["reason"]


def test_provider_quota_failure_keeps_an_eligible_migration_reviewable(tmp_path):
    model = "example/reviewer:free"

    def handler(request):
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": model,
                            "supported_parameters": ["response_format"],
                            "pricing": {"prompt": "0", "completion": "0"},
                        }
                    ]
                },
            )
        return httpx.Response(429)

    reviewer = FreeReviewer("test-key", model, "example-provider", httpx.MockTransport(handler))
    jobs = RepositoryJobs(tmp_path / "jobs.db", reviewer)
    job = jobs.create(example_snapshot(), PYDANTIC, True)
    assert job["review"]["status"] == "unavailable"
    assert job["state"] == "review"
    assert jobs.export(job["id"], job["plan_digest"])["state"] == "exported"
