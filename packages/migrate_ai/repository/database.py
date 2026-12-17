"""Connection and parameter conventions for local and PostgreSQL job storage."""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

DATABASE_ENV = "MIGRATE_AI_DATABASE_URL"


class JobConnection:
    def __init__(self, connection: sqlite3.Connection | psycopg.Connection):
        self.connection = connection

    def _sql(self, query: str) -> str:
        return (
            query.replace("?", "%s") if isinstance(self.connection, psycopg.Connection) else query
        )

    def execute(self, query: str, parameters: tuple = ()):
        return self.connection.execute(self._sql(query), parameters)

    def executemany(self, query: str, parameters: Sequence[tuple]) -> None:
        with closing(self.connection.cursor()) as cursor:
            cursor.executemany(self._sql(query), parameters)

    def ensure_owner(self, table: str) -> None:
        """Give pre-preview rows the local-only owner while adding visitor scopes."""
        if isinstance(self.connection, psycopg.Connection):
            self.execute(
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS owner TEXT NOT NULL DEFAULT ''"
            )
        else:
            columns = self.execute(f"PRAGMA table_info({table})").fetchall()
            if not any(column["name"] == "owner" for column in columns):
                self.execute(f"ALTER TABLE {table} ADD COLUMN owner TEXT NOT NULL DEFAULT ''")


@contextmanager
def job_connection(path: Path, dsn: str | None) -> Iterator[JobConnection]:
    if dsn:
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5) as connection:
            yield JobConnection(connection)
    else:
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield JobConnection(connection)
