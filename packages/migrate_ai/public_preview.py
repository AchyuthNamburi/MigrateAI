"""Anonymous browser-session authority and limits for the public preview."""

import hashlib
import hmac
import os
import re
import secrets
from dataclasses import dataclass, field
from time import time

COOKIE = "__Host-migrate-preview"
SESSION_SECONDS = 24 * 60 * 60
PREVIEW_ARCHIVE_BYTES = 6 * 1024 * 1024
PREVIEW_EXPANDED_BYTES = 32 * 1024 * 1024
PREVIEW_FILE_COUNT = 2000
PREVIEW_JOB_TTL_HOURS = 4
PREVIEW_GLOBAL_IMPORTS = 12
PREVIEW_VISITOR_ANALYSES = 4
PREVIEW_GLOBAL_ANALYSES = 24
PREVIEW_VISITOR_PENDING = 2

HOST_PATTERN = re.compile(
    r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
)
SESSION_PATTERN = re.compile(r"([a-f0-9]{48})\.([0-9]{1,11})\.([a-f0-9]{64})")


@dataclass(frozen=True)
class PublicPreview:
    host: str
    secret: bytes = field(repr=False)

    def __post_init__(self) -> None:
        if not HOST_PATTERN.fullmatch(self.host):
            raise ValueError("The public preview requires its exact HTTPS hostname.")
        if len(self.secret) < 32:
            raise ValueError("The public preview requires a session secret of at least 32 bytes.")

    @classmethod
    def from_environment(cls) -> "PublicPreview | None":
        profile = os.getenv("MIGRATE_AI_PROFILE", "local")
        if profile == "local":
            return None
        if profile != "public_preview":
            raise ValueError("Use the local or public_preview profile.")
        host = os.getenv("MIGRATE_AI_PUBLIC_HOST") or os.getenv("RENDER_EXTERNAL_HOSTNAME", "")
        return cls(host.lower(), os.getenv("MIGRATE_AI_SESSION_SECRET", "").encode())

    @property
    def origin(self) -> str:
        return f"https://{self.host}"

    def issue_cookie(self) -> str:
        value = f"{secrets.token_hex(24)}.{int(time()) + SESSION_SECONDS}"
        return f"{value}.{self._signature(value)}"

    def owner(self, cookie: str | None) -> str | None:
        match = SESSION_PATTERN.fullmatch(cookie or "")
        if match is None or int(match[2]) <= time():
            return None
        if not hmac.compare_digest(self._signature(f"{match[1]}.{match[2]}"), match[3]):
            return None
        return hashlib.sha256(match[1].encode()).hexdigest()

    def _signature(self, value: str) -> str:
        return hmac.digest(self.secret, value.encode(), "sha256").hex()
