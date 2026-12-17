"""Run the independent contract against the bundled, trusted app in two environments."""

import json
import os
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

from migrate_ai.domain import CheckResult, CheckStatus, sha256
from migrate_ai.fixtures.fastapi_contract import CHECKS

FIXTURES = Path(__file__).with_name("fixtures")
DEFAULT_ENVIRONMENTS = Path("verification/environments")
CONTRACT_PATH = FIXTURES / "fastapi_contract.py"
SOURCE_PATH = FIXTURES / "fastapi_v1.py"


@dataclass(frozen=True)
class Environment:
    root: Path
    runtime_requirements: dict[str, str]
    check_requirements: dict[str, str]
    digest: str

    @classmethod
    def load(cls, root: Path) -> "Environment":
        project_bytes = (root / "pyproject.toml").read_bytes()
        lock_bytes = (root / "uv.lock").read_bytes()
        config = tomllib.loads(project_bytes.decode())
        runtime = dict(pin.split("==", 1) for pin in config["project"]["dependencies"])
        checks = dict(pin.split("==", 1) for pin in config["dependency-groups"]["dev"])
        digest = sha256(f"{sha256(project_bytes)}:{sha256(lock_bytes)}".encode())
        return cls(root.resolve(), runtime, runtime | checks, digest)

    @property
    def python(self) -> Path:
        relative = "Scripts/python.exe" if os.name == "nt" else "bin/python"
        return self.root / ".venv" / relative


def run_contract(source: bytes, contract: bytes, environment: Environment) -> CheckResult:
    if not environment.python.is_file():
        return CheckResult(
            CheckStatus.UNAVAILABLE,
            detail=f"Missing environment at {environment.root}. Run make bootstrap.",
        )

    with tempfile.TemporaryDirectory(prefix="migrate-ai-check-") as directory:
        root = Path(directory)
        source_path = root / "app.py"
        contract_path = root / "contract.py"
        source_path.write_bytes(source)
        contract_path.write_bytes(contract)
        try:
            completed = subprocess.run(
                [
                    str(environment.python),
                    "-I",
                    str(contract_path),
                    str(source_path),
                    json.dumps(environment.check_requirements, sort_keys=True),
                ],
                cwd=root,
                env={"PATH": os.defpath, "PYTHONIOENCODING": "utf-8"},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return CheckResult(CheckStatus.UNAVAILABLE, detail="Fixture verification timed out")
        except OSError as error:
            return CheckResult(
                CheckStatus.UNAVAILABLE, detail=f"Cannot start fixture verification: {error}"
            )

    if completed.returncode != 0:
        return CheckResult(
            CheckStatus.FAILED,
            detail=completed.stderr[-2000:].strip() or f"Exit code {completed.returncode}",
        )

    try:
        payload = json.loads(completed.stdout)
        status = payload["status"]
        installed = payload["installed"]
        if not isinstance(installed, dict) or not all(
            isinstance(value, str) for value in installed.values()
        ):
            raise ValueError("Invalid installed versions")
        if status == "unavailable" or installed != environment.check_requirements:
            return CheckResult(
                CheckStatus.UNAVAILABLE,
                versions=installed,
                detail="Installed versions differ from the verification environment. Run make bootstrap.",
            )
        checks = payload["checks"]
        if (
            status != "completed"
            or not isinstance(checks, dict)
            or checks.keys() != set(CHECKS)
            or not all(type(value) is bool for value in checks.values())
        ):
            raise ValueError("Invalid check outcomes")
    except (TypeError, ValueError, KeyError):
        return CheckResult(
            CheckStatus.FAILED, detail="The contract did not return the expected check results"
        )

    outcome = CheckStatus.PASSED if all(checks.values()) else CheckStatus.FAILED
    return CheckResult(outcome, checks, installed)
