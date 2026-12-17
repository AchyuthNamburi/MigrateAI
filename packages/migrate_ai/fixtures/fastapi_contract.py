"""Independent checks run against the original app and the candidate app."""

import importlib.util
import json
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

CHECKS = ("item_response", "integer_coercion", "missing_field", "invalid_integer", "openapi_route")


def main(source: Path, requirements: dict[str, str]) -> int:
    installed = {}
    for name in requirements:
        try:
            installed[name] = version(name)
        except PackageNotFoundError:
            installed[name] = "missing"
    if installed != requirements:
        print(json.dumps({"status": "unavailable", "installed": installed}))
        return 0

    from fastapi.testclient import TestClient

    spec = importlib.util.spec_from_file_location("fixture_app", source)
    if spec is None or spec.loader is None:
        raise RuntimeError("The fixture could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    with TestClient(module.app) as client:
        valid = client.post("/items", json={"name": " Pencil ", "quantity": 2})
        coerced = client.post("/items", json={"name": "Pencil", "quantity": "2"})
        missing = client.post("/items", json={"name": "Pencil"})
        invalid = client.post("/items", json={"name": "Pencil", "quantity": "many"})
        schema = client.get("/openapi.json")

    expected_item = {"name": "Pencil", "quantity": 2}
    outcomes = {
        "item_response": valid.status_code == 201 and valid.json() == expected_item,
        "integer_coercion": coerced.status_code == 201 and coerced.json() == expected_item,
        "missing_field": missing.status_code == 422
        and missing.json()["detail"][0]["loc"] == ["body", "quantity"],
        "invalid_integer": invalid.status_code == 422
        and invalid.json()["detail"][0]["loc"] == ["body", "quantity"],
        "openapi_route": schema.status_code == 200
        and "201"
        in schema.json().get("paths", {}).get("/items", {}).get("post", {}).get("responses", {}),
    }
    print(json.dumps({"status": "completed", "checks": outcomes, "installed": installed}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), json.loads(sys.argv[2])))
