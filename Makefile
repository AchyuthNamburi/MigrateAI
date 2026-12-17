UV ?= uv
NPM ?= npm

.PHONY: bootstrap bootstrap-django bootstrap-react lint test smoke smoke-django smoke-react dashboard worker checkpoint-setup

bootstrap:
	$(UV) sync --locked --extra dashboard
	$(UV) sync --locked --project verification/environments/baseline
	$(UV) sync --locked --project verification/environments/target

bootstrap-django:
	@for stage in 42 50 51 52; do $(UV) sync --locked --python 3.11 --project verification/environments/django-$$stage || exit $$?; done

bootstrap-react:
	$(NPM) --prefix verification/react/baseline ci --ignore-scripts --no-audit --no-fund
	$(NPM) --prefix verification/react/target ci --ignore-scripts --no-audit --no-fund

lint:
	$(UV) run --locked --extra dashboard ruff check .
	$(UV) run --locked --extra dashboard ruff format --check .

test:
	$(UV) run --locked --extra dashboard pytest

smoke:
	$(UV) run --locked --extra dashboard pytest tests/test_cli.py -k real_migration

smoke-django:
	MIGRATE_AI_TEST_DJANGO=1 $(UV) run --locked --extra dashboard pytest tests/test_django_adapter.py -k runtime_contract

smoke-react:
	MIGRATE_AI_TEST_REACT=1 $(UV) run --locked --extra dashboard pytest tests/test_react_adapter.py -k browser_contract

dashboard:
	$(UV) run --locked --extra dashboard uvicorn migrate_ai.api:app --host 127.0.0.1 --port 8000

worker:
	$(UV) run --locked --extra dashboard python -m migrate_ai.repository.worker

checkpoint-setup:
	$(UV) run --locked --extra dashboard python -m migrate_ai.agents.checkpoints
