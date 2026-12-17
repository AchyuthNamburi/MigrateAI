"""LangGraph checkpoint backend selection and operator setup."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.sqlite import SqliteSaver

CHECKPOINT_ENV = "MIGRATE_AI_CHECKPOINT_DATABASE_URL"


@contextmanager
def checkpoints(local: Path, dsn: str | None) -> Iterator[BaseCheckpointSaver]:
    if dsn:
        with PostgresSaver.from_conn_string(dsn) as saver:
            yield saver
    else:
        with SqliteSaver.from_conn_string(str(local)) as saver:
            yield saver


def setup_postgres() -> None:
    dsn = os.getenv(CHECKPOINT_ENV)
    if not dsn:
        raise SystemExit(f"Set {CHECKPOINT_ENV} to a PostgreSQL connection string first.")
    with PostgresSaver.from_conn_string(dsn) as saver:
        saver.setup()


if __name__ == "__main__":
    setup_postgres()
