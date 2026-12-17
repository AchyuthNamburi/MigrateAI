"""SQLite storage for local jobs, immutable plans, and ordered events."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from migrate_ai.domain import CheckResult, JobStatus, Plan, WorkflowError

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    plan_digest TEXT NOT NULL,
    plan TEXT NOT NULL,
    baseline TEXT NOT NULL,
    target TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    status TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_job_id ON events(job_id, id);
"""


@dataclass(frozen=True)
class Job:
    id: str
    status: JobStatus
    plan_digest: str
    plan: Plan
    baseline: CheckResult
    target: CheckResult | None
    events: list[dict[str, str]]


class JobStore:
    def __init__(self, database: Path):
        self.database = database
        database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.executescript(SCHEMA)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection

    @staticmethod
    def _event(connection: sqlite3.Connection, job_id: str, status: JobStatus) -> None:
        connection.execute(
            "INSERT INTO events(job_id, status, recorded_at) VALUES (?, ?, ?)",
            (job_id, status, datetime.now(UTC).isoformat()),
        )

    def create(self, plan: Plan, baseline: CheckResult, status: JobStatus) -> Job:
        job_id = str(uuid4())
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO jobs(id, status, plan_digest, plan, baseline) VALUES (?, ?, ?, ?, ?)",
                (
                    job_id,
                    status,
                    plan.digest,
                    json.dumps(asdict(plan)),
                    json.dumps(asdict(baseline)),
                ),
            )
            self._event(connection, job_id, status)
        return self.get(job_id)

    def get(self, job_id: str) -> Job:
        with self._connection() as connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise WorkflowError(f"Unknown job {job_id}")
            events = connection.execute(
                "SELECT status, recorded_at FROM events WHERE job_id = ? ORDER BY id", (job_id,)
            ).fetchall()
        plan_data = json.loads(row["plan"])
        plan_data["checks"] = tuple(plan_data["checks"])
        plan = Plan(**plan_data)
        if plan.digest != row["plan_digest"]:
            raise WorkflowError(f"Stored plan integrity check failed for {job_id}")
        return Job(
            job_id,
            JobStatus(row["status"]),
            row["plan_digest"],
            plan,
            CheckResult(**json.loads(row["baseline"])),
            CheckResult(**json.loads(row["target"])) if row["target"] is not None else None,
            [dict(event) for event in events],
        )

    def transition(self, job: Job, status: JobStatus, result: CheckResult | None = None) -> Job:
        target = json.dumps(asdict(result)) if result is not None else None
        with self._connection() as connection:
            changed = connection.execute(
                """
                UPDATE jobs SET status = ?, target = COALESCE(?, target)
                WHERE id = ? AND status = ? AND plan_digest = ?
                AND (SELECT COUNT(*) FROM events WHERE job_id = ?) = ?
                """,
                (status, target, job.id, job.status, job.plan_digest, job.id, len(job.events)),
            ).rowcount
            if changed != 1:
                raise WorkflowError(f"Job {job.id} changed concurrently. Check its current status.")
            self._event(connection, job.id, status)
        return self.get(job.id)
