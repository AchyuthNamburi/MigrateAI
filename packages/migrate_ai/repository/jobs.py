"""Persist local repository plans and export only the approved snapshot revision."""

import json
import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from migrate_ai.agents.reviewer import FreeReviewer
from migrate_ai.agents.workflow import ENGINE, AgentWorkflow, stable_json
from migrate_ai.domain import sha256
from migrate_ai.public_preview import PREVIEW_JOB_TTL_HOURS
from migrate_ai.repository.archive import write_archive
from migrate_ai.repository.database import DATABASE_ENV, JobConnection, job_connection
from migrate_ai.repository.github import RepositoryError, Snapshot
from migrate_ai.repository.planning import plan_snapshot

MAX_JOBS = 8
RETENTION_DAYS = 7
logger = logging.getLogger(__name__)


class RepositoryJobs:
    def __init__(
        self,
        database: Path,
        reviewer: FreeReviewer | None = None,
        *,
        permits_private: Callable[[str], bool] | None = None,
        public_preview: bool = False,
    ):
        self.database = database
        self.dsn = os.getenv(DATABASE_ENV) or None
        self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.agents = AgentWorkflow(database, reviewer)
        self.permits_private = permits_private
        self.public_preview = public_preview
        with self._connection() as connection:
            if self.dsn:
                connection.execute("SELECT pg_advisory_xact_lock(744391115)")
            else:
                connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS repository_jobs (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, state TEXT NOT NULL,
                    summary TEXT NOT NULL, source_zip BYTEA, export_zip BYTEA
                )
            """)
            connection.ensure_owner("repository_jobs")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS repository_jobs_owner ON repository_jobs (owner, created_at)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS checkpoint_cleanup (id TEXT PRIMARY KEY)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS checkpoint_intents (id TEXT PRIMARY KEY, created_at TEXT NOT NULL)"
            )

            connection.execute(
                "CREATE TABLE IF NOT EXISTS repository_retention (singleton INTEGER PRIMARY KEY)"
            )
            connection.execute("INSERT INTO repository_retention VALUES (1) ON CONFLICT DO NOTHING")

    def _connection(self):
        return job_connection(self.database, self.dsn)

    def _accessible(self, summary: dict) -> bool:
        return summary.get("visibility") != "private" or (
            self.permits_private is not None and self.permits_private(summary["repository"])
        )

    def _check_access(self, summary: dict) -> None:
        if not self._accessible(summary):
            raise RepositoryError(
                "repository_access_denied",
                "The repository is outside this workspace's private repository allowlist.",
                403,
            )

    def create(
        self,
        snapshot: Snapshot,
        selection: str = "auto",
        review: bool = False,
        *,
        identity: tuple[str, str] | None = None,
        on_publish: Callable[[JobConnection], None] | None = None,
        owner: str = "",
    ) -> dict:
        now = datetime.now(UTC)
        cutoff = self._cutoff()
        job_id, created_at = identity or (str(uuid4()), now.isoformat())
        metadata = {
            "id": job_id,
            "created_at": created_at,
            "repository": snapshot.repository,
            "ref": snapshot.ref,
            "commit": snapshot.commit,
            "source_sha256": sha256(snapshot.archive),
            "verification": "static_only",
        }
        if snapshot.private:
            metadata["visibility"] = "private"
        if self.public_preview and (not owner or snapshot.private or review):
            raise RepositoryError(
                "preview_scope",
                "The public preview supports deterministic analysis of public repositories only.",
                403,
            )
        self._check_access(metadata)
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO checkpoint_intents VALUES (?, ?) ON CONFLICT DO NOTHING",
                (job_id, now.isoformat()),
            )
        try:
            summary = self.agents.plan(snapshot, metadata, selection, review)
        except Exception:
            if on_publish is None:
                with self._connection() as connection:
                    connection.execute("DELETE FROM checkpoint_intents WHERE id = ?", (job_id,))
                    connection.execute(
                        "INSERT INTO checkpoint_cleanup VALUES (?) ON CONFLICT DO NOTHING",
                        (job_id,),
                    )
                self._prune_checkpoints()
            raise
        state = "review" if summary["reason"] is None else "unsupported"
        with self._connection() as connection:
            connection.execute(
                "UPDATE repository_retention SET singleton = singleton WHERE singleton = 1"
            )
            if on_publish is not None:
                on_publish(connection)
            connection.execute(
                """INSERT INTO repository_jobs (id, created_at, state, summary, source_zip, owner)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    summary["id"],
                    summary["created_at"],
                    state,
                    json.dumps(summary),
                    snapshot.archive if state == "review" else None,
                    owner,
                ),
            )
            scope = "owner <> ''" if self.public_preview else "owner = ''"
            pruned = connection.execute(
                f"""
                DELETE FROM repository_jobs WHERE {scope} AND (created_at < ? OR id IN (
                    SELECT id FROM (
                        SELECT id, ROW_NUMBER() OVER (ORDER BY created_at DESC, id DESC) AS job_rank
                        FROM repository_jobs WHERE {scope}
                    ) AS ranked WHERE job_rank > ?
                )) RETURNING id
            """,
                (cutoff, MAX_JOBS),
            ).fetchall()
            if self.public_preview:
                pruned += connection.execute(
                    """
                    DELETE FROM repository_jobs WHERE id IN (
                        SELECT id FROM repository_jobs WHERE owner = ?
                        ORDER BY created_at DESC, id DESC LIMIT 100 OFFSET 3
                    ) RETURNING id
                """,
                    (owner,),
                ).fetchall()
            connection.execute("DELETE FROM checkpoint_intents WHERE id = ?", (job_id,))
            abandoned = connection.execute(
                "DELETE FROM checkpoint_intents WHERE created_at < ? RETURNING id",
                ((now - timedelta(hours=2)).isoformat(),),
            ).fetchall()
            connection.executemany(
                "INSERT INTO checkpoint_cleanup VALUES (?) ON CONFLICT DO NOTHING",
                [(row["id"],) for row in (*pruned, *abandoned)],
            )
        self._prune_checkpoints()
        return summary | {"state": state}

    def _prune_checkpoints(self) -> None:
        with self._connection() as connection:
            rows = connection.execute("SELECT id FROM checkpoint_cleanup LIMIT 16").fetchall()
            try:
                self.agents.forget([row["id"] for row in rows])
            except Exception:
                logger.warning("Deferred migration checkpoint cleanup after a storage error")
                return
            connection.executemany(
                "DELETE FROM checkpoint_cleanup WHERE id = ?", [(row["id"],) for row in rows]
            )

    def _cutoff(self) -> str:
        age = (
            timedelta(hours=PREVIEW_JOB_TTL_HOURS)
            if self.public_preview
            else timedelta(days=RETENTION_DAYS)
        )
        return (datetime.now(UTC) - age).isoformat()

    def list(self, *, owner: str = "") -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT summary, state FROM repository_jobs WHERE owner = ? AND created_at >= ? ORDER BY created_at DESC",
                (owner, self._cutoff()),
            ).fetchall()
        keys = {"id", "repository", "ref", "commit", "created_at", "file_count", "visibility"}
        summaries = [(json.loads(row["summary"]), row["state"]) for row in rows]
        return [
            {key: value for key, value in summary.items() if key in keys} | {"state": state}
            for summary, state in summaries
            if self._accessible(summary)
        ]

    def _find(self, connection: JobConnection, job_id: str, fields: str, owner: str):
        row = connection.execute(
            f"SELECT {fields} FROM repository_jobs WHERE id = ? AND owner = ? AND created_at >= ?",
            (job_id, owner, self._cutoff()),
        ).fetchone()
        if row is None:
            raise RepositoryError(
                "job_not_found", "This migration has expired or could not be found.", 404
            )
        return row

    def get(self, job_id: str, *, owner: str = "") -> dict:
        with self._connection() as connection:
            row = self._find(connection, job_id, "summary, state", owner)
        summary = json.loads(row["summary"])
        self._check_access(summary)
        return summary | {"state": row["state"]}

    def approve(self, job_id: str, digest: str, *, owner: str = "") -> dict:
        """Validate an approval before scheduling any export work."""
        with self._connection() as connection:
            row = self._find(connection, job_id, "summary, state", owner)
        return self._approval(row, digest)

    def _approval(self, row, digest: str) -> dict:
        summary = json.loads(row["summary"])
        self._check_access(summary)
        stored_digest = summary.pop("plan_digest")
        if digest != stored_digest or digest != sha256(stable_json(summary).encode()):
            raise RepositoryError(
                "stale_plan", "The approval must match the plan you reviewed.", 409
            )
        if row["state"] not in {"review", "exported"}:
            raise RepositoryError(
                "unsupported", "This migration has no supported changes to export.", 409
            )
        return summary | {"plan_digest": digest, "state": row["state"]}

    def export(
        self,
        job_id: str,
        digest: str,
        *,
        on_publish: Callable[[JobConnection], None] | None = None,
        owner: str = "",
    ) -> dict:
        with self._connection() as connection:
            row = self._find(connection, job_id, "summary, state, source_zip", owner)
            summary = self._approval(row, digest)
            if row["state"] == "exported":
                if on_publish is not None:
                    on_publish(connection)
                return summary
            source = row["source_zip"]
        if source is None or sha256(source) != summary["source_sha256"]:
            raise RepositoryError(
                "stale_plan", "The stored snapshot no longer matches the approved plan.", 409
            )
        snapshot = Snapshot(
            summary["repository"],
            summary["ref"],
            summary["commit"],
            source,
            summary.get("visibility") == "private",
        )
        engine = summary.get("engine")
        if engine == ENGINE:
            result = self.agents.release(job_id, snapshot, digest)
        elif engine is None:
            result = self._export_legacy(snapshot, summary)
        else:
            raise RepositoryError(
                "stale_plan", "This job uses a newer workflow version. Analyze it again.", 409
            )
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE repository_jobs SET state = 'exported', source_zip = NULL, export_zip = ?
                WHERE id = ? AND owner = ? AND state = 'review'
            """,
                (result, job_id, owner),
            )
            self._find(connection, job_id, "id", owner)
            if on_publish is not None:
                on_publish(connection)
        return self.get(job_id, owner=owner)

    @staticmethod
    def _export_legacy(snapshot: Snapshot, summary: dict) -> bytes:
        plan, members = plan_snapshot(snapshot)
        if plan.reason or plan.describe(members)["changes"] != summary["changes"]:
            raise RepositoryError(
                "stale_plan", "The available changes differ from the plan. Analyze again.", 409
            )
        return write_archive(
            f"{snapshot.repository.split('/')[-1]}-migrated", members, plan.changes
        )

    def archive(self, job_id: str, *, owner: str = "") -> tuple[str, bytes]:
        with self._connection() as connection:
            row = self._find(connection, job_id, "summary, state, export_zip", owner)
        summary = json.loads(row["summary"])
        self._check_access(summary)
        if row["state"] != "exported":
            raise RepositoryError(
                "approval_required", "Approve the migration before downloading its ZIP.", 409
            )
        name = summary["repository"].split("/")[-1]
        return f"{name}-migrated.zip", row["export_zip"]
