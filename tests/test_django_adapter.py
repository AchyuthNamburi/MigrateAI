import os
import subprocess
from pathlib import Path

import pytest

from migrate_ai.adapters.capabilities import DJANGO
from migrate_ai.adapters.django_v52 import patch_utc_imports
from migrate_ai.repository.planning import example_snapshot, plan_snapshot
from migrate_ai.verification import FIXTURES

ROOT = Path(__file__).resolve().parents[1]


def test_django_adapter_limits_rewrites_to_the_recognized_import():
    source = b"from django.utils.timezone import utc as zone\r\nimport django.utils.timezone as tz\r\nprint(tz.utc)\r\n"
    updated, edits = patch_utc_imports(source)
    assert edits == 1
    assert (
        updated
        == b"from datetime import timezone as zone\r\nzone = zone.utc\r\nimport django.utils.timezone as tz\r\nprint(tz.utc)\r\n"
    )
    unsafe = b"from django.utils.timezone import now, utc\nfrom django.utils.timezone import utc; print(utc)\n"
    assert patch_utc_imports(unsafe) == (unsafe, 0)


def test_django_preview_updates_the_dependency_and_view():
    draft, _ = plan_snapshot(example_snapshot(DJANGO), DJANGO)
    assert draft.reason is None
    assert draft.changes["requirements.txt"] == b"Django==5.2.20\n"
    assert b"from datetime import timezone as utc" in draft.changes["app.py"]
    assert any("5.0 and 5.1" in note for note in draft.notices)


def test_runtime_contract_across_django_upgrade_checkpoints(tmp_path):
    if os.getenv("MIGRATE_AI_TEST_DJANGO") != "1":
        pytest.skip(
            "Run make bootstrap-django and make smoke-django to exercise pinned Django runtimes"
        )
    draft, _ = plan_snapshot(example_snapshot(DJANGO), DJANGO)
    migrated = tmp_path / "migrated.py"
    migrated.write_bytes(draft.changes["app.py"])
    interpreter_name = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    for stage, version, app in (
        ("42", "4.2.30", FIXTURES / "django_v42.py"),
        ("42", "4.2.30", migrated),
        ("50", "5.0.14", migrated),
        ("51", "5.1.15", migrated),
        ("52", "5.2.20", migrated),
    ):
        interpreter = (
            ROOT / "verification" / "environments" / f"django-{stage}" / ".venv" / interpreter_name
        )
        assert interpreter.is_file(), (
            f"Missing test environment {interpreter.parent.parent}. Run make bootstrap-django."
        )
        completed = subprocess.run(
            [str(interpreter), "-I", str(FIXTURES / "django_contract.py"), str(app), version],
            cwd=tmp_path,
            env={"PATH": os.defpath},
            timeout=20,
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, (
            f"Django {version}\n{completed.stdout}\n{completed.stderr}"
        )
