import json

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from migrate_ai.repository.github import GitHubSnapshots, RepositoryError
from migrate_ai.repository.github_app import GitHubApp
from migrate_ai.repository.jobs import RepositoryJobs
from migrate_ai.repository.planning import example_snapshot

SHA = "5" * 40
TOKEN = "ghs_example_scoped_token"


def test_private_import_uses_one_read_only_token_and_honors_local_revocation(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    app = GitHubApp("example-client", "1234", key, frozenset({"demo/private"}))
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/app/installations/1234/access_tokens":
            assertion = request.headers["Authorization"].removeprefix("Bearer ")
            claims = jwt.decode(
                assertion, key.public_key(), algorithms=["RS256"], issuer="example-client"
            )
            assert 0 < claims["exp"] - claims["iat"] <= 600
            assert json.loads(request.content) == {
                "repositories": ["private"],
                "permissions": {"contents": "read"},
            }
            return httpx.Response(
                201,
                json={
                    "token": TOKEN,
                    "permissions": {"contents": "read", "metadata": "read"},
                    "repositories": [{"full_name": "demo/private"}],
                },
            )
        if request.url.host == "codeload.github.com":
            assert "Authorization" not in request.headers
            return httpx.Response(200, content=example_snapshot().archive)
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if request.url.path == "/repos/demo/private":
            return httpx.Response(
                200, json={"private": True, "full_name": "demo/private", "default_branch": "main"}
            )
        if request.url.path == "/repos/demo/private/commits/main":
            return httpx.Response(200, json={"sha": SHA})
        assert request.url.path == f"/repos/demo/private/zipball/{SHA}"
        return httpx.Response(
            302,
            headers={
                "Location": f"https://codeload.github.com/demo/private/zip/{SHA}?token=signed-archive-access"
            },
        )

    github = GitHubSnapshots(httpx.MockTransport(handler), app=app)
    snapshot = github.fetch("https://github.com/demo/private", None)
    assert snapshot.private and snapshot.commit == SHA
    database = tmp_path / "jobs.db"
    jobs = RepositoryJobs(database, permits_private=github.permits_private)
    job = jobs.create(snapshot, review=True)
    assert job["review"]["status"] == "skipped"
    assert jobs.export(job["id"], job["plan_digest"])["state"] == "exported"
    assert jobs.archive(job["id"])[1].startswith(b"PK")
    revoked = RepositoryJobs(database)
    assert revoked.list() == []
    with pytest.raises(RepositoryError, match="outside this workspace"):
        revoked.archive(job["id"])
    assert len(requests) == 5
    assert TOKEN.encode() not in database.read_bytes()


def test_outside_the_private_allowlist_does_not_mint_a_token():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    app = GitHubApp("example-client", "1234", key, frozenset({"demo/private"}))

    def handler(request):
        assert request.url.path == "/repos/demo/other"
        assert "Authorization" not in request.headers
        return httpx.Response(404)

    github = GitHubSnapshots(httpx.MockTransport(handler), app=app)
    with pytest.raises(RepositoryError, match="could not find"):
        github.fetch("https://github.com/demo/other", None)
