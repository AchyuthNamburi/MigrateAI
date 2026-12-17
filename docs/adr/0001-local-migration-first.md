# 0001. Build the local migration first

Status **Accepted for the initial increment**

The first acceptance path runs one trusted FastAPI app from Pydantic 1 to 2. A Python CLI connects real test outcomes, an approved plan, and an exported patch early. The framework-specific rule and the contract harness live separately so each can be reviewed on its own.

Use SQLite as local job and event storage for this increment. A single database transaction records each state change and its event. A compare-and-swap on the stored status and event count prevents a competing process from committing the same transition. A verified job can be reopened or exported in a fresh CLI process. A stopped verification can be rerun from the recorded approval because execution uses a fresh temporary directory and has no external effects.

The project specification calls for PostgreSQL, a durable LangGraph checkpointer, and a queue for the full product. The SQLite schema is a single-user demo implementation. Phase 1 service contracts and PostgreSQL integration remain open, along with phase 6 orchestration and restart acceptance. Python 3.13 is the local default because it is installed in this workspace and runs the Pydantic 1 baseline. The package declares Python 3.12 and 3.13 as supported runtimes, and this delivery records the runtime actually tested.

The adapter implements the `BaseModel.dict()` to `model_dump()` rule for direct calls on simple local models. The versions and independently verified HTTP behaviors are specific to the supplied fixture. Each dependency profile has its own lockfile, and the approval digest covers both profiles, the contract, and the exact patch. [Pydantic migration guide](https://docs.pydantic.dev/latest/migration/#changes-to-pydanticbasemodel), [FastAPI migration guide](https://fastapi.tiangolo.com/how-to/migrate-from-pydantic-v1-to-pydantic-v2/), [uv locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/).
