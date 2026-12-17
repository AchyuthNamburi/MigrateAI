"""Durable job delivery for repository imports and approved exports."""

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Literal
from uuid import uuid4

from migrate_ai.domain import sha256
from migrate_ai.public_preview import (
    PREVIEW_GLOBAL_ANALYSES,
    PREVIEW_GLOBAL_IMPORTS,
    PREVIEW_JOB_TTL_HOURS,
    PREVIEW_VISITOR_ANALYSES,
    PREVIEW_VISITOR_PENDING,
)
from migrate_ai.repository.database import DATABASE_ENV, JobConnection, job_connection
from migrate_ai.repository.github import RepositoryError, Snapshot

OperationKind = Literal["import", "example", "export"]
MAX_ATTEMPTS = 3
MAX_PENDING = 10
LEASE_SECONDS = 90
HISTORY_SECONDS = 7 * 86400


class LeaseLost(Exception):
    """A worker can no longer publish for this operation."""


@dataclass(frozen=True)
class Lease:
    id: str
    kind: OperationKind
    payload: dict
    token: str
    attempt: int
    created_at: str
    owner: str = ""


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


class OperationQueue:
    def __init__(
        self, database: Path, *, clock: Callable[[], float] = time, public_preview: bool = False
    ):
        self.clock = clock
        self.database = database
        self.dsn = os.getenv(DATABASE_ENV) or None
        self.public_preview = public_preview
        database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._connection() as connection:
            if self.dsn:
                connection.execute("SELECT pg_advisory_xact_lock(744391115)")
            else:
                connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS migration_operations (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
                    payload TEXT NOT NULL, deduplication TEXT UNIQUE,
                    created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL,
                    available_at DOUBLE PRECISION NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
                    lease_token TEXT, lease_until DOUBLE PRECISION,
                    snapshot BYTEA, snapshot_metadata TEXT,
                    job_id TEXT, error_code TEXT, error_message TEXT
                )
            """)
            connection.ensure_owner("migration_operations")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS migration_operations_owner ON migration_operations (owner, created_at)"
            )
            connection.execute("""
                CREATE INDEX IF NOT EXISTS migration_operations_due
                ON migration_operations (state, available_at, lease_until)
            """)
            connection.execute(
                "CREATE TABLE IF NOT EXISTS operation_admission (id INTEGER PRIMARY KEY)"
            )
            connection.execute("INSERT INTO operation_admission VALUES (1) ON CONFLICT DO NOTHING")
            if public_preview:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS preview_github_attempts (occurred_at DOUBLE PRECISION NOT NULL)"
                )

    def _connection(self):
        return job_connection(self.database, self.dsn)

    def _history_cutoff(self) -> float:
        lifetime = PREVIEW_JOB_TTL_HOURS * 3600 if self.public_preview else HISTORY_SECONDS
        return self.clock() - lifetime

    @staticmethod
    def _summary(row) -> dict:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "state": row["state"],
            "created_at": _iso(row["created_at"]),
            "updated_at": _iso(row["updated_at"]),
            "next_attempt_at": _iso(row["available_at"]) if row["state"] == "queued" else None,
            "attempt": row["attempt"],
            "job_id": row["job_id"],
            "error_code": row["error_code"],
            "error_message": row["error_message"],
        }

    def enqueue(self, kind: OperationKind, payload: dict, *, owner: str = "") -> dict:
        if self.public_preview and not owner:
            raise RepositoryError(
                "preview_session_required", "Start a browser session before submitting work.", 401
            )
        now = self.clock()
        identifier = str(uuid4())
        data = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        fingerprint = f"{owner}:{data}" if owner else data
        key = sha256(fingerprint.encode()) if kind == "export" else None
        scope = "owner <> ''" if self.public_preview else "owner = ''"
        with self._connection() as connection:
            connection.execute("UPDATE operation_admission SET id = id WHERE id = 1")
            connection.execute(
                f"""
                DELETE FROM migration_operations WHERE {scope} AND updated_at < ?
                AND state IN ('succeeded', 'failed', 'cancelled')
            """,
                (self._history_cutoff(),),
            )
            if key:
                existing = connection.execute(
                    "SELECT * FROM migration_operations WHERE deduplication = ? AND owner = ?",
                    (key, owner),
                ).fetchone()
                if existing:
                    return self._summary(existing)
            pending = connection.execute(
                f"SELECT COUNT(*) AS count FROM migration_operations WHERE {scope} AND state IN ('queued', 'running')"
            ).fetchone()
            if pending["count"] >= MAX_PENDING:
                raise RepositoryError(
                    "queue_full",
                    "The migration queue is full. Wait for an operation to finish.",
                    429,
                )
            if self.public_preview:
                self._preview_admission(connection, owner, kind, now)
            row = connection.execute(
                """
                INSERT INTO migration_operations
                    (id, kind, state, payload, deduplication, created_at, updated_at, available_at, owner)
                VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?) RETURNING *
            """,
                (identifier, kind, data, key, now, now, now, owner),
            ).fetchone()
        return self._summary(row)

    @staticmethod
    def _preview_admission(
        connection: JobConnection, owner: str, kind: OperationKind, now: float
    ) -> None:
        counts = connection.execute(
            """
            SELECT COUNT(CASE WHEN owner = ? AND state IN ('queued', 'running') THEN 1 END) AS visitor_pending,
                   COUNT(CASE WHEN owner = ? AND kind != 'export' AND created_at >= ? THEN 1 END) AS visitor_recent,
                   COUNT(CASE WHEN owner != '' AND kind != 'export' AND created_at >= ? THEN 1 END) AS total_recent
            FROM migration_operations
        """,
            (owner, owner, now - 3600, now - 3600),
        ).fetchone()
        if counts["visitor_pending"] >= PREVIEW_VISITOR_PENDING:
            raise RepositoryError(
                "preview_limit",
                "Finish or cancel a pending operation before starting another.",
                429,
            )
        if kind != "export" and (
            counts["visitor_recent"] >= PREVIEW_VISITOR_ANALYSES
            or counts["total_recent"] >= PREVIEW_GLOBAL_ANALYSES
        ):
            raise RepositoryError(
                "preview_limit",
                "The hourly free preview analysis limit has been reached. Try again later.",
                429,
            )

    def reserve_github_attempt(self, lease: Lease) -> None:
        if not self.public_preview:
            return
        now = self.clock()
        with self._connection() as connection:
            connection.execute("UPDATE operation_admission SET id = id WHERE id = 1")
            self._update(connection, lease, "updated_at = updated_at")
            connection.execute(
                "DELETE FROM preview_github_attempts WHERE occurred_at < ?", (now - 3600,)
            )
            count = connection.execute(
                "SELECT COUNT(*) AS count FROM preview_github_attempts"
            ).fetchone()["count"]
            if count >= PREVIEW_GLOBAL_IMPORTS:
                raise RepositoryError(
                    "preview_github_limit",
                    "The shared free GitHub import limit has been reached. Try again later or use an example.",
                    429,
                )
            connection.execute("INSERT INTO preview_github_attempts VALUES (?)", (now,))

    def get(self, identifier: str, *, owner: str = "") -> dict:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT id, kind, state, created_at, updated_at, available_at, attempt,
                       job_id, error_code, error_message FROM migration_operations WHERE id = ? AND owner = ?
                       AND (state IN ('queued', 'running') OR updated_at >= ?)
            """,
                (identifier, owner, self._history_cutoff()),
            ).fetchone()
        if row is None:
            raise RepositoryError(
                "operation_not_found",
                "This migration operation does not exist or has expired.",
                404,
            )
        return self._summary(row)

    def recent(self, *, owner: str = "") -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT id, kind, state, created_at, updated_at, available_at, attempt,
                       job_id, error_code, error_message FROM migration_operations
                WHERE state != 'succeeded' AND owner = ?
                  AND (state IN ('queued', 'running') OR updated_at >= ?)
                ORDER BY created_at DESC, id DESC LIMIT 10
            """,
                (owner, self._history_cutoff()),
            ).fetchall()
        return [self._summary(row) for row in rows]

    def claim(self) -> Lease | None:
        now = self.clock()
        token = str(uuid4())
        locking = " FOR UPDATE SKIP LOCKED" if self.dsn else ""
        scope = "owner <> ''" if self.public_preview else "owner = ''"
        with self._connection() as connection:
            connection.execute(
                f"""
                UPDATE migration_operations SET state = 'failed', updated_at = ?,
                    error_code = 'lease_exhausted', error_message = 'The worker could not finish this operation.',
                    snapshot = NULL, snapshot_metadata = NULL, lease_token = NULL,
                    lease_until = NULL, deduplication = NULL
                WHERE {scope} AND state = 'running' AND lease_until <= ? AND attempt >= ?
            """,
                (now, now, MAX_ATTEMPTS),
            )
            row = connection.execute(
                f"""
                WITH next_task AS (
                    SELECT id FROM migration_operations
                    WHERE {scope} AND attempt < ? AND ((state = 'queued' AND available_at <= ?)
                      OR (state = 'running' AND lease_until <= ?))
                    ORDER BY available_at, created_at, id LIMIT 1{locking}
                )
                UPDATE migration_operations SET state = 'running', attempt = attempt + 1,
                    updated_at = ?, lease_until = ?, lease_token = ?,
                    error_code = NULL, error_message = NULL
                WHERE id IN (SELECT id FROM next_task) AND attempt < ?
                    AND ((state = 'queued' AND available_at <= ?) OR (state = 'running' AND lease_until <= ?))
                RETURNING id, kind, payload, attempt, created_at, owner
            """,
                (MAX_ATTEMPTS, now, now, now, now + LEASE_SECONDS, token, MAX_ATTEMPTS, now, now),
            ).fetchone()
        if row is None:
            return None
        return Lease(
            row["id"],
            row["kind"],
            json.loads(row["payload"]),
            token,
            row["attempt"],
            _iso(row["created_at"]),
            row["owner"],
        )

    def _update(
        self, connection: JobConnection, lease: Lease, assignments: str, parameters: tuple = ()
    ) -> None:
        now = self.clock()
        result = connection.execute(
            f"""
            UPDATE migration_operations SET {assignments}
            WHERE id = ? AND owner = ? AND lease_token = ? AND state = 'running' AND lease_until > ?
        """,
            (*parameters, lease.id, lease.owner, lease.token, now),
        )
        if result.rowcount != 1:
            raise LeaseLost

    def renew(self, lease: Lease) -> None:
        with self._connection() as connection:
            self._update(connection, lease, "lease_until = ?", (self.clock() + LEASE_SECONDS,))

    def snapshot(self, lease: Lease) -> Snapshot | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT snapshot, snapshot_metadata FROM migration_operations
                WHERE id = ? AND owner = ? AND lease_token = ? AND state = 'running' AND lease_until > ?
            """,
                (lease.id, lease.owner, lease.token, self.clock()),
            ).fetchone()
        if row is None:
            raise LeaseLost
        if row["snapshot"] is None:
            return None
        metadata = json.loads(row["snapshot_metadata"])
        if metadata.pop("sha256") != sha256(row["snapshot"]):
            raise RepositoryError(
                "snapshot_corrupt",
                "The pinned archive no longer matches its recorded checksum.",
                409,
            )
        return Snapshot(**metadata, archive=row["snapshot"])

    def pin_snapshot(self, lease: Lease, snapshot: Snapshot) -> None:
        metadata = {
            "repository": snapshot.repository,
            "ref": snapshot.ref,
            "commit": snapshot.commit,
            "sha256": sha256(snapshot.archive),
            "private": snapshot.private,
        }
        with self._connection() as connection:
            self._update(
                connection,
                lease,
                "snapshot = ?, snapshot_metadata = ?",
                (snapshot.archive, json.dumps(metadata)),
            )

    def finish(self, connection: JobConnection, lease: Lease, job_id: str) -> None:
        self._update(
            connection,
            lease,
            """state = 'succeeded', updated_at = ?, job_id = ?,
            snapshot = NULL, snapshot_metadata = NULL, lease_until = NULL, lease_token = NULL""",
            (self.clock(), job_id),
        )

    def fail(self, lease: Lease, error: RepositoryError, retry_delay: float | None = None) -> None:
        now = self.clock()
        with self._connection() as connection:
            if retry_delay is not None and lease.attempt < MAX_ATTEMPTS:
                self._update(
                    connection,
                    lease,
                    """state = 'queued', updated_at = ?, available_at = ?,
                    error_code = ?, error_message = ?, lease_token = NULL, lease_until = NULL""",
                    (now, now + retry_delay, error.code, str(error)),
                )
            else:
                self._update(
                    connection,
                    lease,
                    """state = 'failed', updated_at = ?, error_code = ?, error_message = ?,
                    snapshot = NULL, snapshot_metadata = NULL, lease_token = NULL, lease_until = NULL, deduplication = NULL""",
                    (now, error.code, str(error)),
                )

    def cancel(self, identifier: str, *, owner: str = "") -> dict:
        with self._connection() as connection:
            row = connection.execute(
                """
                UPDATE migration_operations SET state = 'cancelled', updated_at = ?, snapshot = NULL,
                    snapshot_metadata = NULL, lease_token = NULL, lease_until = NULL, deduplication = NULL
                WHERE id = ? AND owner = ? AND state IN ('queued', 'running') RETURNING *
            """,
                (self.clock(), identifier, owner),
            ).fetchone()
        if row is not None:
            return self._summary(row)
        current = self.get(identifier, owner=owner)
        if current["state"] != "cancelled":
            raise RepositoryError("operation_finished", "This operation has already finished.", 409)
        return current
