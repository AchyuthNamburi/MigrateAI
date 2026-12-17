"""Independent HTTP and ORM checks for the trusted Django example."""

import importlib.util
import sys
from pathlib import Path

import django
from django.conf import settings
from django.db import connection
from django.test import Client


def main(source: Path, expected_version: str) -> None:
    assert django.get_version() == expected_version
    settings.configure(
        SECRET_KEY="bundled-fixture-only",
        ROOT_URLCONF="example_app",
        ALLOWED_HOSTS=["testserver"],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
        USE_TZ=True,
        TIME_ZONE="UTC",
    )
    django.setup()
    spec = importlib.util.spec_from_file_location("example_app", source)
    assert spec is not None and spec.loader is not None
    example = importlib.util.module_from_spec(spec)
    sys.modules["example_app"] = example
    spec.loader.exec_module(example)
    with connection.schema_editor() as editor:
        editor.create_model(example.Event)
    response = Client().post("/events/")
    assert response.status_code == 201
    assert response.json() == {"at": "2025-01-01T12:30:00+00:00"}
    assert example.Event.objects.count() == 1
    assert example.Event.objects.get().at.isoformat() == "2025-01-01T12:30:00+00:00"
    assert Client().get("/missing/").status_code == 404


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
