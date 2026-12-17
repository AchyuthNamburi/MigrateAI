"""Plan, approve, verify, and export the first migration."""

import difflib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from migrate_ai.adapters.pydantic_v2 import GUIDE, RULE_ID, propose
from migrate_ai.domain import CheckStatus, JobStatus, Plan, WorkflowError, sha256
from migrate_ai.fixtures.fastapi_contract import CHECKS
from migrate_ai.store import Job, JobStore
from migrate_ai.verification import CONTRACT_PATH, SOURCE_PATH, Environment, run_contract

BASELINE_OUTCOME = {
    CheckStatus.PASSED: JobStatus.AWAITING_APPROVAL,
    CheckStatus.FAILED: JobStatus.BASELINE_FAILED,
    CheckStatus.UNAVAILABLE: JobStatus.BASELINE_UNAVAILABLE,
}
TARGET_OUTCOME = {
    CheckStatus.PASSED: JobStatus.VERIFIED,
    CheckStatus.FAILED: JobStatus.TARGET_FAILED,
    CheckStatus.UNAVAILABLE: JobStatus.TARGET_UNAVAILABLE,
}


def _diff(name: str, before: str, after: str) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(True), after.splitlines(True), f"a/{name}", f"b/{name}"
        )
    )


def _requirements(environment: Environment) -> str:
    return "".join(
        f"{name}=={version}\n" for name, version in sorted(environment.runtime_requirements.items())
    )


@dataclass(frozen=True)
class PreparedMigration:
    plan: Plan
    source: bytes
    candidate: bytes
    contract: bytes
    baseline: Environment
    target: Environment


class MigrationWorkflow:
    def __init__(self, store: JobStore, environments: Path):
        self.store = store
        self.environments = environments

    def _prepare(self) -> PreparedMigration:
        source = SOURCE_PATH.read_bytes()
        contract = CONTRACT_PATH.read_bytes()
        baseline = Environment.load(self.environments / "baseline")
        target = Environment.load(self.environments / "target")
        candidate, edits = propose(source)
        if not edits:
            raise WorkflowError("The trusted fixture no longer matches the Pydantic migration rule")
        if not (source.endswith(b"\n") and candidate.endswith(b"\n")):
            raise WorkflowError("The trusted fixture must end with a newline for patch export")
        patch = _diff("app.py", source.decode(), candidate.decode())
        patch += _diff("requirements.txt", _requirements(baseline), _requirements(target))
        plan = Plan(
            schema_version=1,
            rule=RULE_ID,
            evidence_url=GUIDE,
            source_sha256=sha256(source),
            candidate_sha256=sha256(candidate),
            contract_sha256=sha256(contract),
            baseline_environment_sha256=baseline.digest,
            target_environment_sha256=target.digest,
            baseline_requirements=baseline.runtime_requirements,
            target_requirements=target.runtime_requirements,
            checks=CHECKS,
            patch=patch,
        )
        return PreparedMigration(plan, source, candidate, contract, baseline, target)

    def plan(self) -> Job:
        prepared = self._prepare()
        result = run_contract(prepared.source, prepared.contract, prepared.baseline)
        return self.store.create(prepared.plan, result, BASELINE_OUTCOME[result.status])

    def approve(self, job_id: str, digest: str) -> Job:
        job = self.store.get(job_id)
        if job.plan_digest != digest:
            raise WorkflowError("Approval must include the exact digest shown in the plan")
        if job.status == JobStatus.APPROVED:
            return job
        if job.status != JobStatus.AWAITING_APPROVAL:
            raise WorkflowError(f"Cannot approve a job in status {job.status}")
        return self.store.transition(job, JobStatus.APPROVED)

    def run(self, job_id: str) -> Job:
        job = self.store.get(job_id)
        if job.status == JobStatus.VERIFIED:
            return job
        if job.status not in {JobStatus.APPROVED, JobStatus.TARGET_UNAVAILABLE}:
            raise WorkflowError(
                f"Cannot run a job in status {job.status}. A passing baseline and approval are required."
            )
        prepared = self._prepare()
        if prepared.plan.digest != job.plan_digest:
            raise WorkflowError(
                "Migration inputs changed since approval. Create and review a new plan."
            )
        result = run_contract(prepared.candidate, prepared.contract, prepared.target)
        return self.store.transition(job, TARGET_OUTCOME[result.status], result)

    def export(self, job_id: str, output: Path) -> Job:
        job = self.store.get(job_id)
        if job.status != JobStatus.VERIFIED:
            raise WorkflowError(
                f"Patch export requires a verified job. Current status is {job.status}."
            )
        with tempfile.TemporaryDirectory(
            prefix=".migrate-ai-export-", dir=output.parent
        ) as directory:
            temporary = Path(directory) / "migration.patch"
            temporary.write_bytes(job.plan.patch.encode())
            os.link(temporary, output)
        return job
