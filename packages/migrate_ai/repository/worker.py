"""Worker process for the durable migration operation queue."""

import logging
import signal
from contextlib import suppress
from pathlib import Path
from threading import Event, Thread

from migrate_ai.agents.reviewer import FreeReviewer
from migrate_ai.repository.archive import validate_preview_archive
from migrate_ai.repository.github import GitHubSnapshots, RepositoryError
from migrate_ai.repository.jobs import RepositoryJobs
from migrate_ai.repository.operations import Lease, LeaseLost, OperationQueue
from migrate_ai.repository.planning import example_snapshot

DEFAULT_DB = Path(".migrate-ai/repository-jobs.sqlite3")
logger = logging.getLogger(__name__)


class MigrationWorker:
    def __init__(self, queue: OperationQueue, jobs: RepositoryJobs, github: GitHubSnapshots):
        self.queue = queue
        self.jobs = jobs
        self.github = github

    def _heartbeat(self, lease: Lease, stop: Event) -> None:
        while not stop.wait(15):
            try:
                self.queue.renew(lease)
            except LeaseLost:
                return
            except Exception:
                logger.warning("A migration worker could not renew its operation lease")

    def _execute(self, lease: Lease) -> None:
        data = lease.payload
        if lease.kind == "export":
            job_id = data["job_id"]
            self.jobs.export(
                job_id,
                data["plan_digest"],
                on_publish=lambda connection: self.queue.finish(connection, lease, job_id),
                owner=lease.owner,
            )
            return

        snapshot = self.queue.snapshot(lease)
        if snapshot is None:
            if lease.kind == "example":
                snapshot = example_snapshot(data["migration_id"])
            else:
                self.queue.reserve_github_attempt(lease)
                snapshot = self.github.fetch(data["repository_url"], data["ref"])
            if self.queue.public_preview:
                validate_preview_archive(snapshot.archive)
            self.queue.pin_snapshot(lease, snapshot)
        self.jobs.create(
            snapshot,
            data["migration_id"],
            data["ai_review"],
            identity=(lease.id, lease.created_at),
            on_publish=lambda connection: self.queue.finish(connection, lease, lease.id),
            owner=lease.owner,
        )

    def run_one(self) -> bool:
        lease = self.queue.claim()
        if lease is None:
            return False
        stop = Event()
        heartbeat = Thread(target=self._heartbeat, args=(lease, stop), daemon=True)
        heartbeat.start()
        try:
            self._execute(lease)
        except LeaseLost:
            logger.info("A migration worker lost its lease before publishing")
        except RepositoryError as error:
            delay = error.retry_after
            if delay is None and error.code in {"github_unavailable", "github_timeout"}:
                delay = 5 * 2 ** (lease.attempt - 1)
            if self.queue.public_preview and delay is not None and delay > 300:
                delay = None
            with suppress(LeaseLost):
                self.queue.fail(lease, error, delay)
        except Exception:
            logger.exception("Unexpected migration worker error")
            with suppress(LeaseLost):
                self.queue.fail(
                    lease,
                    RepositoryError(
                        "worker_error",
                        "The migration worker could not complete the operation.",
                        500,
                    ),
                )
        finally:
            stop.set()
            heartbeat.join(timeout=2)
        return True

    def run(self, stop: Event) -> None:
        while not stop.is_set():
            try:
                worked = self.run_one()
            except Exception:
                logger.exception("Migration worker storage is unavailable")
                stop.wait(3)
                continue
            if not worked:
                stop.wait(0.5)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    stop = Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    github = GitHubSnapshots.from_environment()
    worker = MigrationWorker(
        OperationQueue(DEFAULT_DB),
        RepositoryJobs(
            DEFAULT_DB, FreeReviewer.from_environment(), permits_private=github.permits_private
        ),
        github,
    )
    logger.info("Migration worker started")
    worker.run(stop)


if __name__ == "__main__":
    main()
