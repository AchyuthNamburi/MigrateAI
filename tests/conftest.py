"""Keep application test collection and fixtures away from operator accounts."""

import pytest

OPERATOR_SETTINGS = (
    "MIGRATE_AI_PROFILE",
    "MIGRATE_AI_PUBLIC_HOST",
    "MIGRATE_AI_SESSION_SECRET",
    "MIGRATE_AI_PREVIEW_DB",
    "MIGRATE_AI_DATABASE_URL",
    "MIGRATE_AI_CHECKPOINT_DATABASE_URL",
    "MIGRATE_AI_WORKER_MODE",
    "MIGRATE_AI_GITHUB_APP_CLIENT_ID",
    "MIGRATE_AI_GITHUB_INSTALLATION_ID",
    "MIGRATE_AI_GITHUB_APP_KEY_FILE",
    "MIGRATE_AI_GITHUB_PRIVATE_REPOSITORIES",
    "MIGRATE_AI_OPENROUTER_API_KEY",
    "MIGRATE_AI_OPENROUTER_MODEL",
    "MIGRATE_AI_OPENROUTER_PROVIDER",
    "MIGRATE_AI_FREE_ACCOUNT_VERIFIED",
)


def pytest_configure(config: pytest.Config) -> None:
    environment = pytest.MonkeyPatch()
    for name in OPERATOR_SETTINGS:
        environment.delenv(name, raising=False)
    config.add_cleanup(environment.undo)
