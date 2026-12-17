"""Fail-closed entry point for the small HTTPS-proxied public preview."""

import os

import uvicorn

from migrate_ai.public_preview import PublicPreview


def main() -> None:
    if PublicPreview.from_environment() is None:
        raise SystemExit("Set MIGRATE_AI_PROFILE=public_preview before binding the public preview.")
    uvicorn.run(
        "migrate_ai.api:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
        workers=1,
        proxy_headers=False,
        server_header=False,
        limit_concurrency=16,
        timeout_keep_alive=5,
    )


if __name__ == "__main__":
    main()
