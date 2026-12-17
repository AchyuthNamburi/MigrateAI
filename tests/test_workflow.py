import shutil
from pathlib import Path

import pytest

from migrate_ai.domain import CheckResult, CheckStatus, JobStatus, WorkflowError
from migrate_ai.store import JobStore
from migrate_ai.workflow import MigrationWorkflow

ENVIRONMENTS = Path(__file__).resolve().parents[1] / "verification" / "environments"


@pytest.fixture
def workflow(tmp_path):
    environments = tmp_path / "environments"
    shutil.copytree(ENVIRONMENTS, environments, ignore=shutil.ignore_patterns(".venv"))
    return MigrationWorkflow(JobStore(tmp_path / "jobs.sqlite3"), environments)


def stub_checks(monkeypatch, *statuses):
    results = iter(statuses)
    monkeypatch.setattr("migrate_ai.workflow.run_contract", lambda *_: CheckResult(next(results)))


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (CheckStatus.FAILED, JobStatus.BASELINE_FAILED),
        (CheckStatus.UNAVAILABLE, JobStatus.BASELINE_UNAVAILABLE),
    ],
)
def test_failed_or_unavailable_baseline_blocks_approval(workflow, monkeypatch, outcome, status):
    stub_checks(monkeypatch, outcome)
    job = workflow.plan()
    assert job.status == status
    with pytest.raises(WorkflowError, match="Cannot approve"):
        workflow.approve(job.id, job.plan_digest)


def test_changed_environment_invalidates_approval(workflow, monkeypatch):
    stub_checks(monkeypatch, CheckStatus.PASSED)
    job = workflow.plan()
    workflow.approve(job.id, job.plan_digest)
    lock = workflow.environments / "target" / "uv.lock"
    lock.write_bytes(lock.read_bytes() + b"\n")

    with pytest.raises(WorkflowError, match="inputs changed"):
        workflow.run(job.id)


def test_target_unavailable_can_resume_and_target_failure_blocks_export(
    workflow, monkeypatch, tmp_path
):
    stub_checks(monkeypatch, CheckStatus.PASSED, CheckStatus.UNAVAILABLE, CheckStatus.FAILED)
    job = workflow.plan()
    workflow.approve(job.id, job.plan_digest)
    assert workflow.run(job.id).status == JobStatus.TARGET_UNAVAILABLE
    failed = workflow.run(job.id)
    assert failed.status == JobStatus.TARGET_FAILED
    output = tmp_path / "migration.patch"
    with pytest.raises(WorkflowError, match="requires a verified job"):
        workflow.export(job.id, output)
    assert not output.exists()


def test_concurrent_transition_cannot_duplicate_an_event(workflow, monkeypatch):
    stub_checks(monkeypatch, CheckStatus.PASSED)
    job = workflow.plan()
    workflow.approve(job.id, job.plan_digest)
    with pytest.raises(WorkflowError, match="changed concurrently"):
        workflow.store.transition(job, JobStatus.APPROVED)
    assert len(workflow.store.get(job.id).events) == 2
