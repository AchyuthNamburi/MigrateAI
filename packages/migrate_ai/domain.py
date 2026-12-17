"""Data recorded by the local migration workflow."""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum


class JobStatus(StrEnum):
    BASELINE_FAILED = "baseline_failed"
    BASELINE_UNAVAILABLE = "baseline_unavailable"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    TARGET_FAILED = "target_failed"
    TARGET_UNAVAILABLE = "target_unavailable"
    VERIFIED = "verified"


class CheckStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


class WorkflowError(ValueError):
    """An operation could not proceed at the current job revision or status."""


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True)
class Plan:
    schema_version: int
    rule: str
    evidence_url: str
    source_sha256: str
    candidate_sha256: str
    contract_sha256: str
    baseline_environment_sha256: str
    target_environment_sha256: str
    baseline_requirements: dict[str, str]
    target_requirements: dict[str, str]
    checks: tuple[str, ...]
    patch: str

    @property
    def digest(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode())


@dataclass(frozen=True)
class CheckResult:
    status: CheckStatus
    checks: dict[str, bool] = field(default_factory=dict)
    versions: dict[str, str] = field(default_factory=dict)
    detail: str = ""
