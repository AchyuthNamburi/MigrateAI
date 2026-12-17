import stat
import zipfile
from io import BytesIO

import httpx
import pytest

from migrate_ai.api import PREFIX, create_app
from migrate_ai.repository.archive import Member, read_archive, write_archive
from migrate_ai.repository.github import GitHubSnapshots, RepositoryError

COMMIT = "a" * 40
SOURCE = b"""from pydantic import BaseModel

class Item(BaseModel):
    name: str

def create(item: Item):
    return item.dict()
"""
FILES = {
    "src/app.py": Member(SOURCE),
    "requirements.txt": Member(b"fastapi==0.115.14\npydantic==1.10.26 # reviewed pin\n"),
    "assets/data.dat": Member(b"\x00\xff\x10"),
    "scripts/start.sh": Member(b"#!/bin/sh\nexit 0\n", executable=True),
    ".github/workflows/ci.yml": Member(b"name: Existing CI\n"),
}


def github_transport(
    files=FILES, redirect="https://codeload.github.com/demo/project/legacy.zip/" + COMMIT
):
    calls = []

    def handler(request):
        calls.append((request.url.host, request.url.path))
        if request.url.path == "/repos/demo/project":
            return httpx.Response(200, json={"private": False, "default_branch": "main"})
        if request.url.path.startswith("/repos/demo/project/commits/"):
            return httpx.Response(200, json={"sha": COMMIT})
        if request.url.path == f"/repos/demo/project/zipball/{COMMIT}":
            return httpx.Response(302, headers={"Location": redirect})
        if request.url.host == "codeload.github.com":
            return httpx.Response(200, content=write_archive("project-source", files, {}))
        pytest.fail(f"Unexpected outbound request: {request.url}")

    return GitHubSnapshots(httpx.MockTransport(handler)), calls


@pytest.fixture
def anyio_backend():
    return "asyncio"


def client_for(tmp_path, github):
    app = create_app(tmp_path / "jobs.db", github, ("testserver",))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.anyio
async def test_dashboard_exports_all_files_at_the_approved_commit(tmp_path):
    github, calls = github_transport()
    async with client_for(tmp_path, github) as client:
        assert "Migrate a repository." in (await client.get("/")).text
        assert (await client.get("/assets/dashboard.js")).status_code == 200
        created = await client.post(
            PREFIX,
            json={"repository_url": "https://github.com/demo/project.git", "ref": "feature/api"},
        )
        assert created.status_code == 201
        job = created.json()
        assert job["commit"] == COMMIT
        assert job["file_count"] == len(FILES)
        assert job["state"] == "review"
        assert job["verification"] == "static_only"
        assert [entry["path"] for entry in job["changes"]] == ["requirements.txt", "src/app.py"]
        assert calls[1][1] == "/repos/demo/project/commits/feature/api"
        assert calls[2][1] == f"/repos/demo/project/zipball/{COMMIT}"
        item = f"{PREFIX}/{job['id']}"
        assert (await client.get(item + "/archive")).status_code == 409
        assert (
            await client.post(item + "/approve", json={"plan_digest": "f" * 64})
        ).status_code == 409
        approved = await client.post(item + "/approve", json={"plan_digest": job["plan_digest"]})
        assert approved.json()["state"] == "exported"

    async with client_for(tmp_path, github) as reopened:
        download = await reopened.get(item + "/archive")
        history = await reopened.get(PREFIX)
    assert download.headers["content-disposition"] == 'attachment; filename="project-migrated.zip"'
    migrated = read_archive(download.content)
    assert migrated.keys() == FILES.keys()
    assert migrated["src/app.py"].data == SOURCE.replace(b"item.dict()", b"item.model_dump()")
    assert migrated["requirements.txt"].data.endswith(b"pydantic==2.12.5 # reviewed pin\n")
    for path in ("assets/data.dat", "scripts/start.sh", ".github/workflows/ci.yml"):
        assert migrated[path] == FILES[path]
    assert history.json()["jobs"][0]["state"] == "exported"
    assert len(calls) == 4  # Export never fetches a newer branch revision.


@pytest.mark.anyio
async def test_lockfile_leaves_repository_visible_for_manual_review(tmp_path):
    github, _ = github_transport(FILES | {"uv.lock": Member(b"version = 1\n")})
    async with client_for(tmp_path, github) as client:
        response = await client.post(
            PREFIX, json={"repository_url": "https://github.com/demo/project"}
        )
        job = response.json()
        assert job["state"] == "unsupported"
        assert "lockfile" in job["reason"]
        assert job["changes"] == []
        path = f"{PREFIX}/{job['id']}/approve"
        assert (
            await client.post(path, json={"plan_digest": job["plan_digest"]})
        ).status_code == 409


@pytest.mark.anyio
async def test_service_rejects_external_urls_redirects_and_browser_origins(tmp_path):
    github, calls = github_transport(redirect="https://example.org/archive.zip")
    async with client_for(tmp_path, github) as client:
        rejected = await client.post(
            PREFIX, json={"repository_url": "https://github.com@127.0.0.1/project"}
        )
        assert rejected.status_code == 400
        assert calls == []
        rejected = await client.post(PREFIX + "/example", headers={"Origin": "https://example.org"})
        assert rejected.status_code == 403
        result = await client.post(
            PREFIX, json={"repository_url": "https://github.com/demo/project"}
        )
    assert result.status_code == 502
    assert len(calls) == 3


@pytest.mark.parametrize("path", ["root/../outside.py", "root/sub\\file.py", "root/.git/config"])
def test_archive_rejects_unsafe_paths(path):
    data = BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(path, "path handling fixture")
    with pytest.raises(RepositoryError, match="unsafe path"):
        read_archive(data.getvalue())


def test_archive_rejects_links_and_case_collisions():
    data = BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        entry = zipfile.ZipInfo("root/item.py")
        entry.create_system = 3
        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(entry, "example.py")
    with pytest.raises(RepositoryError, match="link"):
        read_archive(data.getvalue())
    with pytest.raises(RepositoryError, match="colliding"):
        read_archive(write_archive("root", {"A.py": Member(b""), "a.py": Member(b"")}, {}))
