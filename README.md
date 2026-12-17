# Migrate AI V2

For a no-cost hosted preview, see the [Render deployment guide](docs/FREE_PREVIEW_DEPLOYMENT.md). The local dashboard and hosted preview have separate security and storage settings.

Migrate AI V2 is a self-hosted software modernization project. The dashboard imports public GitHub repositories, runs discovery, migration, and review in LangGraph, and packages an approved draft as a full source ZIP. The separate CLI demo verifies a bundled FastAPI app in locked Pydantic 1 and 2 environments and exports a Git patch.

## Use the dashboard

From the project root, install the locked Python dependencies and start the local service.

```sh
make bootstrap
make dashboard
```

Open [127.0.0.1:8000](http://127.0.0.1:8000). Paste a public GitHub repository URL and optionally choose a branch, tag, or commit. Select **Analyze repository**, review the file diffs, then select **Approve and prepare ZIP** and **Download ZIP**. **Use bundled example** works without a GitHub request.

The **Migration path** selector offers automatic detection, Pydantic 1 → 2, React 18 → 19, and Django 4.2 → 5.2. Use **Frameworks** to see the capability registry. Each available path shows a static preview. The bundled example follows the selected path. React handles eligible single-package projects and recognized top-level `ReactDOM.render()` calls. Pydantic updates the dependency pin, recognized `BaseModel.dict()` calls, and exact FastAPI pins below 0.100. Django handles eligible direct requirements and recognized `django.utils.timezone.utc` imports. Repositories with conflicting declarations or lockfiles get a manual-review result.

The ZIP contains all regular files from the imported GitHub source snapshot, with original executable flags preserved. Git history and untracked files are outside the source snapshot. Submodule checkouts and unresolved Git LFS objects are outside the ZIP when GitHub supplies only their references. [GitHub source archives](https://docs.github.com/en/repositories/working-with-files/using-files/downloading-source-code-archives).

The repository flow checks syntax and archive contents. Test your repository after extracting the ZIP. The dashboard keeps the most recent eight jobs in `.migrate-ai/repository-jobs.sqlite3`, and a new import prunes records older than seven days. The dashboard and its API are served by one local FastAPI process.

Dashboard imports and approved exports run in a durable queue. The browser shows the operation status and can reopen an unfinished operation from History. `make dashboard` starts an embedded worker for local use. To run the worker independently, start the dashboard with `MIGRATE_AI_WORKER_MODE=external` and run `make worker` from the same project directory with the same database, GitHub App, and review settings. Cancelled jobs cannot publish through an expired or cancelled lease. A replacement worker uses the pinned snapshot when one has already been saved.

## Optional private GitHub imports

The local single-operator dashboard can read an explicit list of private repositories through a GitHub App installed on those repositories. Set Contents permission to **Read-only**. Configure the following environment variables in both the dashboard and standalone worker, when applicable.

```text
MIGRATE_AI_GITHUB_APP_CLIENT_ID
MIGRATE_AI_GITHUB_INSTALLATION_ID
MIGRATE_AI_GITHUB_APP_KEY_FILE=/path/to/owner-only-key.pem
MIGRATE_AI_GITHUB_PRIVATE_REPOSITORIES=owner/repo,owner/another-repo
```

The import issues a short-lived installation token for one requested repository. The key and token stay out of job records, and the token is omitted from the codeload download request. Private jobs skip cloud review. Removing a repository from the local allowlist and restarting the service hides its saved jobs and blocks their review and download. This profile has mocked GitHub App tests. A live installation and production user authorization are separate checks. [GitHub App installation authentication](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app).

## Agent workflow and optional cloud review

The **Agent workflow** panel shows completed stages. LangGraph persists the draft at the approval step so a new app process can finish the export. SQLite is the default for both job records and graph checkpoints. To use PostgreSQL for job records and ZIPs, set `MIGRATE_AI_DATABASE_URL`. To use PostgreSQL for graph checkpoints too, set `MIGRATE_AI_CHECKPOINT_DATABASE_URL` and run `make checkpoint-setup` before starting the dashboard. Both settings can point to the same database. The app creates its job tables when it first uses that database. Existing SQLite jobs stay in the local history database.

To enable the optional cloud checklist, configure an OpenRouter key for a verified free-only account, an explicit `:free` model with structured output, and one approved provider. Load these environment variables before starting the service. Keep actual credentials outside the project files.

```text
MIGRATE_AI_OPENROUTER_API_KEY
MIGRATE_AI_OPENROUTER_MODEL
MIGRATE_AI_OPENROUTER_PROVIDER
MIGRATE_AI_FREE_ACCOUNT_VERIFIED=yes
```

Select **Request cloud review of migration metadata** on a job to opt in. The reviewer receives the path ID and counts, and returns a short checklist. Model and route pricing are checked before inference. The review is advisory, and the approved patch is still produced and checked by deterministic tools. [OpenRouter provider routing](https://openrouter.ai/docs/guides/routing/provider-selection), [LangGraph checkpoints](https://docs.langchain.com/oss/python/langgraph/checkpointers).

## Run the first migration

You need Python 3.12 or 3.13, [uv](https://docs.astral.sh/uv/), and `make`. The test suite also uses Git to validate the exported patch. Run these commands from the repository root. Bootstrap installs the open-source packages for the CLI, tests, and both fixture environments.

```sh
make bootstrap
uv run --locked migrate-ai plan
```

The plan includes the job ID, plan digest, patch preview, and the baseline outcome. Review the output and use the two values in the following commands.

```sh
uv run --locked migrate-ai approve JOB_ID PLAN_DIGEST
uv run --locked migrate-ai run JOB_ID
uv run --locked migrate-ai status JOB_ID
uv run --locked migrate-ai export JOB_ID --output migration.patch
```

The workflow records the plan, approval, and verification outcomes under `.migrate-ai/`. Each command can run in a fresh process. The exported patch updates `app.py` and `requirements.txt` for the supplied example. `uv run --locked migrate-ai inspect PATH_TO_PY` identifies possible edits in a UTF-8 Python file without importing or modifying it.

## Find your way around

| Path | Purpose |
| --- | --- |
| `packages/migrate_ai/cli.py` | CLI commands and arguments |
| `packages/migrate_ai/workflow.py` | Plan, approval, verification, and export sequence |
| `packages/migrate_ai/api.py` | Dashboard API and local request policy |
| `packages/migrate_ai/agents/` | LangGraph workflow, checkpoint selection, and optional cloud reviewer |
| `packages/migrate_ai/repository/` | GitHub snapshots, archive checks, migration drafts, and ZIP export |
| `packages/migrate_ai/web/` | Responsive dashboard, browser workflow, and diff preview |
| `packages/migrate_ai/adapters/` | Framework-specific detection and code transformations |
| `packages/migrate_ai/verification.py` | Trusted fixture execution and dependency profiles |
| `packages/migrate_ai/store.py` | Local job and event persistence |
| `verification/environments/` | Independently locked baseline and target dependencies |
| `tests/` | Adapter, workflow, and CLI tests |
| `docs/IMPLEMENTATION_STATUS.md` | Verified behavior and current gaps |
| `docs/REQUIREMENTS_TRACEABILITY.md` | Master-plan requirements and implementation evidence |
| `MIGRATE_AI_V2_MASTER_PLAN.md` | Product specification and full roadmap |

Run `make lint`, `make test`, and `make smoke` to check the project. For additional bundled fixture checks, use `make bootstrap-django && make smoke-django` with Python 3.11, or `make bootstrap-react && make smoke-react` with Node and Chrome. The Django contract covers original 4.2 and upgraded 4.2, 5.0, 5.1, and 5.2. The React contract renders and updates a counter before and after migration. These fixture checks do not execute repositories submitted through the dashboard. See [implementation status](docs/IMPLEMENTATION_STATUS.md).
