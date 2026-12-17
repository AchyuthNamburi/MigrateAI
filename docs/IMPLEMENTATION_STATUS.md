# Implementation status

## Public preview checkpoint

The Render Free Blueprint runs a single embedded worker and provides static previews for Pydantic, React, and Django. Each browser has a signed HTTPS session and its own job and operation scope. The hosted profile queues bounded public imports, disables private imports and cloud AI, and uses temporary SQLite storage. [Deployment guide](FREE_PREVIEW_DEPLOYMENT.md).

All 47 tests passed with the PostgreSQL, Django, and Chrome checks enabled. The suite covers competing sessions, forged cookies, cross-origin requests, old local rows, and shared import limits. A local HTTPS Chrome run verified readiness, worker-backed ZIP download, and cross-browser access denial. The archived release installed with the Blueprint's locked dependency command and processed an example through its embedded worker. A hosted Render smoke test is still pending.

## Fourth checkpoint

The dashboard queues import and export operations. A leased worker processes them, and the browser can reopen or cancel a pending operation. Operation status and the corresponding job or ZIP commit together. Expired workers are fenced from publication. A recovered import resumes from its saved commit and archive. The local embedded worker and the standalone worker share the same durable SQLite or PostgreSQL queue.

Pydantic, React, and Django are available as static previews. The bundled Django HTTP and ORM contract passed through Django 4.2.30, 5.0.14, 5.1.15, and 5.2.20. The bundled React render-and-click contract passed in Chrome on React 18.3.1 and 19.3.1. The product still does not execute code from imported repositories.

The local single-operator profile supports configured private GitHub App imports. Mock tests check token signing, repository scoping, codeload header isolation, private artifact access, and skipped cloud review. Live credentials or installations were not used. [Decision record](adr/0004-durable-operations-and-runtime-evidence.md).

| Check | Evidence |
| --- | --- |
| `make lint test smoke` | Ruff passed. The default suite passed 38 tests and skipped four environment-dependent tests. The trusted FastAPI fixture passed. |
| Full integration run | All 42 tests passed with disposable PostgreSQL 18.4, Django runtimes, and Chrome enabled. PostgreSQL checkpoint recovery and concurrent delivery to independent workers passed. |
| `make smoke-django` and `make smoke-react` | The pinned Django stages and the before/after Chrome behavior contract passed. |
| Chrome dashboard | Queued Django and live public GitHub example imports both produced ZIPs after approval. The queued Django operation could be reopened by URL. |

## Third checkpoint

The dashboard now uses LangGraph for discovery, migration, review, approval, and static verification. A paused job resumes from its approval checkpoint after an application restart. Job records, ZIPs, and graph checkpoints support local SQLite or PostgreSQL. A retry after graph completion recreates the same approved ZIP without rerunning AI review.

The capability registry exposes Pydantic 1 → 2 and React 18 → 19 static previews and marks the remaining roadmap adapters as planned. React import checks an eligible root `package.json`, updates React dependencies, and uses Tree-sitter to rewrite recognized legacy render entry points. Lockfiles and dependency conflicts stay in manual review. Imported repositories receive syntax and archive checks. The Pydantic CLI fixture still runs independent before/after HTTP tests.

An optional OpenRouter reviewer is gated by operator configuration and per-job opt-in. A bounded metadata payload and structured checklist keep it separate from code generation and tool execution. Mock-provider tests cover the strict request and paid-route rejection. Live provider inference remains pending. [Decision record](adr/0003-checkpointed-agents-and-capabilities.md).

| Check | Evidence |
| --- | --- |
| `make lint test smoke` | Ruff and the trusted CLI smoke test passed. The default test run passed 28 tests and skipped the PostgreSQL test when no test connection was configured. |
| Disposable PostgreSQL 18.4 | The integration test checked that a new app instance could approve a pending workflow and download its ZIP using PostgreSQL job storage and checkpoints. |
| Chrome | The capability selector, agent timeline, approval, and ZIP download worked for both bundled examples. |

## Production release gates still open

| Area | Evidence needed before using the production label |
| --- | --- |
| Framework support | Representative corpora and independent behavior checks for each advertised path. Current runtime evidence covers only the bundled FastAPI, Django, and React fixtures. Thirteen roadmap paths are still planned. |
| AI engineering | Live free-account smoke tests, task-specific model evaluation, quota/backoff and interruption acceptance, and grounding tests. |
| Workflow and infrastructure | Production artifact storage, backup and restore, distributed load and fault tests, Celery/Valkey integration from the master plan, and end-to-end deployment verification. |
| Public execution and authorization | Live private GitHub App verification, tenant isolation, a validated Linux runner for imported code, privacy and retention checks, monitoring, and security release gates. Docker was unavailable in this workspace during this checkpoint. |

## Second checkpoint

The local dashboard takes a public GitHub URL plus an optional ref. The backend resolves it to a commit, imports its source ZIP, identifies eligible Pydantic dependency declarations and source edits, and records a versioned review. The dashboard shows the affected paths and diffs. Approval of the stored plan digest produces a full source ZIP for that commit. Users can reopen recent analyses and exports from History. Use `make dashboard` to start it at `http://127.0.0.1:8000`.

This checkpoint adds work in master-plan phases 4, 7, and 11. It has static syntax checks and ZIP validation for imported repositories. The real before-and-after test suite still applies to the bundled FastAPI CLI fixture. Private repository authorization, broad framework support, lockfile regeneration, LangGraph agents, cloud inference, hosted deployment, and execution of user repositories remain open.

| Check | Evidence |
| --- | --- |
| `make lint test` | Ruff passed and 21 tests passed, including mocked GitHub intake, pinned commits, approval, full ZIP preservation, blocked archive entries, and existing CLI regressions. |
| `node --check packages/migrate_ai/web/dashboard.js` | Browser JavaScript syntax passed. |
| Chrome | Checked a 1440px desktop layout and a 390px mobile layout. Both the bundled example and the public `hongyy101/chat` repository went through review, approval, and ZIP download. The public ZIP had seven entries and contained the updated Pydantic and FastAPI pins. No imported code was run. |

The dashboard uses same-origin HTML, CSS, and JavaScript served by FastAPI. The npm install was declined in this workspace, so this checkpoint uses the existing Python toolchain. [Decision record](adr/0002-repository-zip-dashboard.md).

## First checkpoint

The working increment is a local CLI for one bundled FastAPI app. It covers parts of master-plan phases 0, 1, 4, and 7. The full phase gates remain open.

1. `plan` runs the original app in the baseline environment, then persists the proposed patch and its digest with the baseline outcome.
2. `approve` records explicit approval of that digest. `run` regenerates the candidate from the trusted fixture and checks that the plan inputs still match.
3. `run` verifies the candidate with the same independent contract in the target environment. `status` returns the recorded outcomes and event sequence.
4. `export` writes a Git patch for the app and its dependency manifest after verification passes. `inspect` can analyze a separate Python file without executing it.

The baseline uses FastAPI 0.115.14 and Pydantic 1.10.26. The target uses FastAPI 0.128.0 and Pydantic 2.12.5. The HTTP contract checks successful serialization, integer coercion, the error status and field for missing and invalid values, and the advertised OpenAPI response. The dependency profiles are reproducible from their separate lockfiles.

## Verification

Local verification uses macOS and Python 3.13.14 with uv 0.10.0. The real CLI test starts separate processes for planning, approval, candidate verification, and export. It checks all five HTTP assertions against both versions and uses `git apply --check` and `git apply` on a scratch copy. Workflow failure cases use controlled stub results. No provider keys are involved.

| Command | Evidence |
| --- | --- |
| `make bootstrap` | Installed the project and both locked dependency environments. |
| `make lint` | Ruff lint and format checks passed. |
| `make test` | 14 tests passed, including the real FastAPI migration. |
| `make smoke` | The focused real migration test passed. |
| `uv build --offline` | Built a source archive and wheel. Bootstrap, lint, and all 14 tests passed from a fresh extraction of the source archive. |

## Open work in priority order

1. Complete the foundation phase with the product license decision and service setup. Hosted CI and the Python 3.12 run are pending. The current CI configuration runs the local checks on GitHub once the repo is connected.
2. Add Alembic-managed schema evolution, a production artifact store, and worker delivery with explicit leases and event contracts.
3. Run the configured free-tier review smoke test, add quota controls and fallback policies, and evaluate the model on task-specific fixtures.
4. Extend repository authorization and capability detection, add curated retrieval and further LangGraph handoffs, and expand adapters with independent behavior fixtures.
5. Add live workflow events, GitHub publication, broader migrations, isolated execution, and formal evaluation in the increments described by the [master plan](../MIGRATE_AI_V2_MASTER_PLAN.md).

See the [requirements map](REQUIREMENTS_TRACEABILITY.md) for the implementation evidence and remaining acceptance gates.
