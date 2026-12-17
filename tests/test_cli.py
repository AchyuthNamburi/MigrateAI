import json
import subprocess
import sys
from pathlib import Path

from migrate_ai.fixtures.fastapi_contract import CHECKS
from migrate_ai.verification import SOURCE_PATH

ROOT = Path(__file__).resolve().parents[1]


def invoke(database, *args):
    return subprocess.run(
        [sys.executable, "-m", "migrate_ai.cli", "--database", str(database), *map(str, args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )


def output(result):
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout)


def test_real_migration_uses_actual_environments_and_exports_a_git_patch(tmp_path):
    database = tmp_path / "jobs.sqlite3"
    planned = output(invoke(database, "plan"))
    job_id = planned["id"]
    assert planned["status"] == "awaiting_approval"
    assert planned["baseline"]["checks"] == dict.fromkeys(CHECKS, True)
    assert planned["baseline"]["versions"]["pydantic"] == "1.10.26"

    refused = invoke(database, "run", job_id)
    assert refused.returncode != 0
    assert "approval" in refused.stderr
    assert invoke(database, "approve", job_id, "wrong-digest").returncode != 0
    assert (
        output(invoke(database, "approve", job_id, planned["plan_digest"]))["status"] == "approved"
    )
    verified = output(invoke(database, "run", job_id))
    assert verified["status"] == "verified"
    assert verified["target"]["versions"]["pydantic"] == "2.12.5"
    assert verified["target"]["checks"] == dict.fromkeys(CHECKS, True)
    assert verified == output(invoke(database, "run", job_id))
    assert [event["status"] for event in verified["events"]] == [
        "awaiting_approval",
        "approved",
        "verified",
    ]

    patch = tmp_path / "migration.patch"
    output(invoke(database, "export", job_id, "--output", patch))
    first_export = patch.read_bytes()
    assert invoke(database, "export", job_id, "--output", patch).returncode != 0
    assert patch.read_bytes() == first_export

    (tmp_path / "app.py").write_bytes(SOURCE_PATH.read_bytes())
    requirements = planned["plan"]["baseline_requirements"]
    (tmp_path / "requirements.txt").write_text(
        "".join(f"{name}=={version}\n" for name, version in sorted(requirements.items()))
    )
    subprocess.run(["git", "apply", "--check", str(patch)], cwd=tmp_path, timeout=10, check=True)
    subprocess.run(["git", "apply", str(patch)], cwd=tmp_path, timeout=10, check=True)
    assert ".model_dump()" in (tmp_path / "app.py").read_text()
    assert "pydantic==2.12.5" in (tmp_path / "requirements.txt").read_text()


def test_inspect_does_not_execute_source(tmp_path):
    database = tmp_path / "jobs.sqlite3"
    source = tmp_path / "example.py"
    original = "raise RuntimeError('inspection must not execute code')\n"
    source.write_text(original)
    assert output(invoke(database, "inspect", source))["edits"] == []
    assert source.read_text() == original
    assert not database.exists()
