"""Single-operator GitHub App authorization for specific private repositories."""

import json
import logging
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from time import time

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from migrate_ai.repository.github import (
    API,
    API_HEADERS,
    RepositoryError,
    _read,
    _require_ok,
    is_rate_limited,
    parse_url,
)


@dataclass(frozen=True)
class GitHubApp:
    client_id: str
    installation_id: str
    private_key: RSAPrivateKey = field(repr=False)
    repositories: frozenset[str]

    @classmethod
    def from_environment(cls) -> "GitHubApp | None":
        client_id = os.getenv("MIGRATE_AI_GITHUB_APP_CLIENT_ID", "")
        installation = os.getenv("MIGRATE_AI_GITHUB_INSTALLATION_ID", "")
        key_path = os.getenv("MIGRATE_AI_GITHUB_APP_KEY_FILE", "")
        repositories = os.getenv("MIGRATE_AI_GITHUB_PRIVATE_REPOSITORIES", "")
        if not any((client_id, installation, key_path, repositories)):
            return None
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", client_id)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", installation)
            or not key_path
            or not repositories
        ):
            raise ValueError(
                "Set the GitHub App client ID, installation ID, key file and private repository list together."
            )
        allowed = frozenset(
            "/".join(parse_url(f"https://github.com/{name.strip()}")).lower()
            for name in repositories.split(",")
        )
        try:
            key_file = Path(key_path)
            info = key_file.stat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_size > 16384
                or (os.name == "posix" and info.st_mode & 0o077)
            ):
                raise ValueError("Use a GitHub App PEM file with owner-only permissions.")
            private_key = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
        except OSError as error:
            raise ValueError("The configured GitHub App key file could not be read.") from error
        if not isinstance(private_key, RSAPrivateKey) or private_key.key_size < 2048:
            raise ValueError("The GitHub App key must be RSA with at least 2048 bits.")
        # Private codeload redirects can carry signed tokens in the URL.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        return cls(client_id, installation, private_key, allowed)

    def allows(self, owner: str, repository: str) -> bool:
        return f"{owner}/{repository}".lower() in self.repositories

    def token(self, client: httpx.Client, owner: str, repository: str, deadline: float) -> str:
        if not self.allows(owner, repository):
            raise RepositoryError(
                "private_access_denied",
                "The repository is outside the local GitHub App allowlist.",
                403,
            )
        now = int(time())
        assertion = jwt.encode(
            {"iss": self.client_id, "iat": now - 60, "exp": now + 480},
            self.private_key,
            algorithm="RS256",
        )
        with client.stream(
            "POST",
            f"{API}/app/installations/{self.installation_id}/access_tokens",
            headers=API_HEADERS | {"Authorization": f"Bearer {assertion}"},
            json={"repositories": [repository], "permissions": {"contents": "read"}},
        ) as response:
            if is_rate_limited(response):
                _require_ok(response)
            if response.status_code in {401, 403, 404, 422}:
                raise RepositoryError(
                    "private_access_denied",
                    "The GitHub App could not authorize read access to this repository.",
                    403,
                )
            if response.status_code != 201:
                raise RepositoryError(
                    "github_app_unavailable",
                    "GitHub could not issue a repository installation token.",
                    502,
                )
            payload = json.loads(_read(response, 64 * 1024, deadline))
        if not isinstance(payload, dict):
            raise RepositoryError(
                "invalid_installation_token",
                "GitHub returned an invalid installation token response.",
                502,
            )
        token, permissions = payload.get("token"), payload.get("permissions")
        if (
            not isinstance(token, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,8192}", token)
            or not isinstance(permissions, dict)
            or permissions.get("contents") != "read"
            or any(
                name not in {"contents", "metadata"} or value != "read"
                for name, value in permissions.items()
            )
        ):
            raise RepositoryError(
                "invalid_installation_token",
                "GitHub did not return a read-only installation token.",
                502,
            )
        configured = payload.get("repositories")
        if configured is not None and (
            not isinstance(configured, list)
            or len(configured) != 1
            or not isinstance(configured[0], dict)
            or str(configured[0].get("full_name", "")).lower() != f"{owner}/{repository}".lower()
        ):
            raise RepositoryError(
                "invalid_installation_token",
                "GitHub did not restrict the token to the requested repository.",
                502,
            )
        return token
