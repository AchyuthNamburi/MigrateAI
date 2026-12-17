"""Command-line entry point for the local migration workflow."""

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path

from migrate_ai.adapters.pydantic_v2 import GUIDE, MAX_SOURCE_BYTES, RULE_ID, propose
from migrate_ai.domain import JobStatus
from migrate_ai.store import JobStore
from migrate_ai.verification import DEFAULT_ENVIRONMENTS
from migrate_ai.workflow import MigrationWorkflow


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run and verify the trusted FastAPI migration demo."
    )
    parser.add_argument("--database", default=Path(".migrate-ai/jobs.sqlite3"), type=Path)
    parser.add_argument("--environments", default=DEFAULT_ENVIRONMENTS, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="Find possible Pydantic edits in a Python file")
    inspect.add_argument("path", type=Path)
    commands.add_parser("plan", help="Run the baseline and generate a migration plan")
    approve = commands.add_parser("approve", help="Approve the exact plan digest")
    approve.add_argument("job_id")
    approve.add_argument("plan_digest")
    commands.add_parser("run", help="Verify the approved candidate").add_argument("job_id")
    commands.add_parser("status", help="Show the job, checks, and events").add_argument("job_id")
    export = commands.add_parser("export", help="Write the verified Git patch to a new file")
    export.add_argument("job_id")
    export.add_argument("--output", type=Path, required=True)
    return parser


def _inspect(path: Path) -> None:
    if not path.is_file() or path.suffix != ".py":
        raise ValueError("Provide a regular .py file to inspect")
    with path.open("rb") as source:
        _, edits = propose(source.read(MAX_SOURCE_BYTES + 1))
    print(
        json.dumps(
            {"rule": RULE_ID, "evidence_url": GUIDE, "edits": [asdict(edit) for edit in edits]},
            indent=2,
        )
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "inspect":
            _inspect(args.path)
            return 0

        store = JobStore(args.database)
        workflow = MigrationWorkflow(store, args.environments)
        match args.command:
            case "plan":
                job = workflow.plan()
            case "approve":
                job = workflow.approve(args.job_id, args.plan_digest)
            case "run":
                job = workflow.run(args.job_id)
            case "status":
                job = store.get(args.job_id)
            case "export":
                job = workflow.export(args.job_id, args.output)

        payload = asdict(job)
        if args.command == "export":
            payload["patch_path"] = str(args.output)
        print(json.dumps(payload, indent=2))
        if args.command == "plan" and job.status != JobStatus.AWAITING_APPROVAL:
            return 1
        if args.command == "run" and job.status != JobStatus.VERIFIED:
            return 1
        return 0
    except (OSError, ValueError, SyntaxError, sqlite3.Error) as error:
        print(f"migrate-ai: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
