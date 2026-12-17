import os
import shutil
import subprocess
from pathlib import Path

import pytest

from migrate_ai.adapters.capabilities import REACT, REACT_TARGET
from migrate_ai.domain import sha256
from migrate_ai.repository.archive import Member, write_archive
from migrate_ai.repository.draft import Draft
from migrate_ai.repository.github import Snapshot
from migrate_ai.repository.planning import plan_snapshot
from migrate_ai.verification import FIXTURES

ROOT = Path(__file__).resolve().parents[1]
MAC_CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def _fixture() -> tuple[bytes, Draft]:
    original = (FIXTURES / "react_v18.jsx").read_bytes()
    members = {
        "package.json": Member(b'{"dependencies":{"react":"18.3.1","react-dom":"18.3.1"}}'),
        "app.jsx": Member(original),
    }
    archive = write_archive("counter", members, {})
    draft, _ = plan_snapshot(
        Snapshot("example/counter", "fixture", sha256(archive), archive), REACT
    )
    return original, draft


def test_verified_entry_point_uses_create_root_after_migration():
    _, draft = _fixture()
    assert draft.edits == 1
    assert b"createRoot(container).render(view)" in draft.changes["app.jsx"]


def test_browser_contract_before_and_after_react_upgrade(tmp_path):
    if os.getenv("MIGRATE_AI_TEST_REACT") != "1":
        pytest.skip("Run make bootstrap-react and make smoke-react with Chrome installed")
    node = shutil.which("node")
    chrome = (
        os.getenv("MIGRATE_AI_CHROME") or shutil.which("chromium") or shutil.which("google-chrome")
    )
    if chrome is None and MAC_CHROME.is_file():
        chrome = str(MAC_CHROME)
    assert chrome and node, (
        "The React contract requires Node and a local Chrome or Chromium executable."
    )
    original, draft = _fixture()
    (tmp_path / "contract.js").write_bytes((FIXTURES / "react_contract.js").read_bytes())
    for label, version, candidate in (
        ("baseline", "18.3.1", original),
        ("target", REACT_TARGET, draft.changes["app.jsx"]),
    ):
        environment = ROOT / "verification" / "react" / label
        builder = environment / "node_modules" / "esbuild" / "bin" / "esbuild"
        assert builder.is_file(), (
            "Run make bootstrap-react to install locked verification packages."
        )
        build = subprocess.run(
            [node, str(builder), "--bundle", "--platform=browser", "--format=iife", "--loader=jsx"],
            input=candidate,
            cwd=environment,
            capture_output=True,
            check=True,
            timeout=20,
        )
        (tmp_path / "fixture.js").write_bytes(build.stdout)
        page = tmp_path / "index.html"
        page.write_text(
            '<!doctype html><meta charset="utf-8"><div id="root"></div><script src="fixture.js"></script><script src="contract.js"></script>'
        )
        rendering = subprocess.run(
            [
                chrome,
                "--headless",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={tmp_path / label}",
                "--virtual-time-budget=2500",
                "--dump-dom",
                page.as_uri(),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        assert 'data-contract="passed"' in rendering.stdout, rendering.stdout
        assert f'data-react-version="{version}"' in rendering.stdout
