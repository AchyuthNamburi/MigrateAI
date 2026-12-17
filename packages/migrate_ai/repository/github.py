"""Fetch public GitHub archives at an immutable commit."""

import json
import re
from dataclasses import dataclass
from time import monotonic, time
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit

import httpx

if TYPE_CHECKING:
    from migrate_ai.repository.github_app import GitHubApp

API = "https://api.github.com"
API_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"}
MAX_ARCHIVE_BYTES = 24 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{40}")
OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}")
REF = re.compile(r"[A-Za-z0-9_./-]{1,200}")


class RepositoryError(ValueError):
    def __init__(
        self, code: str, message: str, status: int = 400, *, retry_after: float | None = None
    ):
        super().__init__(message)
        self.code = code
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class Snapshot:
    repository: str
    ref: str
    commit: str
    archive: bytes
    private: bool = False


def parse_url(url: str) -> tuple[str, str]:
    try:
        parsed = urlsplit(url.strip())
    except ValueError as error:
        raise RepositoryError("invalid_url", "Enter a GitHub repository URL.") from error
    parts = parsed.path.strip("/").split("/")
    if (
        parsed.scheme != "https"
        or parsed.netloc.lower() != "github.com"
        or parsed.query
        or parsed.fragment
        or len(parts) != 2
        or not OWNER.fullmatch(parts[0])
    ):
        raise RepositoryError(
            "invalid_url", "Use a URL such as https://github.com/owner/repository."
        )
    repo = parts[1].removesuffix(".git")
    if repo in {".", ".."} or not REPO.fullmatch(repo):
        raise RepositoryError("invalid_url", "Enter a valid GitHub repository name.")
    return parts[0], repo


def _validate_ref(ref: str) -> None:
    segments = ref.split("/")
    if (
        not REF.fullmatch(ref)
        or ".." in ref
        or any(
            not part or part.startswith(".") or part.endswith((".", ".lock")) for part in segments
        )
    ):
        raise RepositoryError("invalid_ref", "Enter a branch, tag, or commit SHA.")


def _require_ok(response: httpx.Response) -> None:
    status = response.status_code
    if status == 404:
        raise RepositoryError(
            "github_not_found", "GitHub could not find that public repository or ref.", 404
        )
    if status == 409:
        raise RepositoryError("empty_repository", "This repository has no commits to import.", 422)
    if is_rate_limited(response):
        retry = response.headers.get("retry-after", "")
        reset = response.headers.get("x-ratelimit-reset", "")
        if re.fullmatch(r"[0-9]{1,10}", retry):
            delay = max(1, int(retry))
        elif response.headers.get("x-ratelimit-remaining") == "0" and re.fullmatch(
            r"[0-9]{1,10}", reset
        ):
            delay = max(1, int(reset) - time())
        else:
            delay = 60
        raise RepositoryError(
            "github_rate_limit",
            "GitHub's public request limit was reached. Try again later.",
            429,
            retry_after=delay,
        )
    if status != 200:
        raise RepositoryError(
            "github_unavailable", "GitHub could not provide this public repository snapshot.", 502
        )


def is_rate_limited(response: httpx.Response) -> bool:
    return response.status_code == 429 or (
        response.status_code == 403
        and (
            response.headers.get("x-ratelimit-remaining") == "0"
            or "retry-after" in response.headers
        )
    )


def _read(response: httpx.Response, maximum: int, deadline: float) -> bytes:
    data = bytearray()
    for chunk in response.iter_bytes(chunk_size=65536):
        if monotonic() > deadline:
            raise RepositoryError(
                "github_timeout", "GitHub took too long to send the repository.", 504
            )
        data.extend(chunk)
        if len(data) > maximum:
            raise RepositoryError(
                "archive_too_large", "The repository exceeds the import size limit.", 413
            )
    return bytes(data)


class GitHubSnapshots:
    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        *,
        app: "GitHubApp | None" = None,
        max_archive_bytes: int = MAX_ARCHIVE_BYTES,
    ):
        self.transport = transport
        self.app = app
        self.max_archive_bytes = max_archive_bytes

    @classmethod
    def from_environment(cls) -> "GitHubSnapshots":
        from migrate_ai.repository.github_app import GitHubApp

        return cls(app=GitHubApp.from_environment())

    def permits_private(self, repository: str) -> bool:
        owner, _, name = repository.partition("/")
        return self.app is not None and self.app.allows(owner, name)

    def fetch(self, url: str, ref: str | None) -> Snapshot:
        owner, repo = parse_url(url)
        if ref:
            _validate_ref(ref)
        base = f"{API}/repos/{owner}/{repo}"
        deadline = monotonic() + 28
        try:
            with httpx.Client(
                timeout=httpx.Timeout(9, connect=5),
                transport=self.transport,
                follow_redirects=False,
                trust_env=False,
                headers={"User-Agent": "Migrate-AI-V2", "Accept-Encoding": "identity"},
            ) as client:
                headers = API_HEADERS.copy()
                if self.app and self.app.allows(owner, repo):
                    headers["Authorization"] = (
                        f"Bearer {self.app.token(client, owner, repo, deadline)}"
                    )
                metadata = self._json(client, base, deadline, headers)
                private = metadata.get("private") is True
                if (
                    metadata.get("disabled")
                    or (private and "Authorization" not in headers)
                    or not isinstance(metadata.get("private"), bool)
                ):
                    raise RepositoryError(
                        "repository_access_denied",
                        "Private GitHub repositories require a configured, allowlisted GitHub App installation.",
                        422,
                    )
                if (
                    private
                    and str(metadata.get("full_name", "")).lower() != f"{owner}/{repo}".lower()
                ):
                    raise RepositoryError(
                        "repository_access_denied",
                        "GitHub returned a private repository outside the authorized request.",
                        403,
                    )
                ref = ref or metadata.get("default_branch")
                if not isinstance(ref, str):
                    raise RepositoryError(
                        "empty_repository", "GitHub did not return a default branch.", 422
                    )
                _validate_ref(ref)
                commit = self._json(
                    client, f"{base}/commits/{quote(ref, safe='')}", deadline, headers
                ).get("sha")
                if not isinstance(commit, str) or not SHA.fullmatch(commit):
                    raise RepositoryError(
                        "invalid_snapshot", "GitHub did not return an immutable commit SHA.", 502
                    )
                archive = self._archive(client, base, commit, deadline, headers)
        except httpx.TimeoutException as error:
            raise RepositoryError(
                "github_timeout", "GitHub took too long to respond.", 504
            ) from error
        except (ValueError, httpx.HTTPError) as error:
            if isinstance(error, RepositoryError):
                raise
            raise RepositoryError(
                "github_unavailable", "Could not read a response from GitHub.", 502
            ) from error
        return Snapshot(f"{owner}/{repo}", ref, commit, archive, private)

    @staticmethod
    def _json(client: httpx.Client, url: str, deadline: float, headers: dict[str, str]) -> dict:
        with client.stream(
            "GET",
            url,
            headers=headers,
        ) as response:
            _require_ok(response)
            payload = json.loads(_read(response, 768 * 1024, deadline))
            if not isinstance(payload, dict):
                raise RepositoryError(
                    "invalid_snapshot", "GitHub returned unexpected repository metadata.", 502
                )
            return payload

    def _archive(
        self, client: httpx.Client, base: str, commit: str, deadline: float, headers: dict[str, str]
    ) -> bytes:
        with client.stream("GET", f"{base}/zipball/{commit}", headers=headers) as response:
            if response.status_code not in {302, 307}:
                _require_ok(response)
                return _read(response, self.max_archive_bytes, deadline)
            location = response.headers.get("location", "")
        redirect = urlsplit(location)
        if redirect.scheme != "https" or redirect.netloc != "codeload.github.com":
            raise RepositoryError(
                "invalid_snapshot", "GitHub sent an unexpected archive location.", 502
            )
        with client.stream("GET", location) as response:
            _require_ok(response)
            return _read(response, self.max_archive_bytes, deadline)
