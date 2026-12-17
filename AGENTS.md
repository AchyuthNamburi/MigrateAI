# Working on Migrate AI V2

- Read `MIGRATE_AI_V2_MASTER_PLAN.md` for product requirements and `docs/IMPLEMENTATION_STATUS.md` for the current checkpoint.
- Keep each increment reviewable. Update the status, requirement evidence, and relevant decision records when behavior or architecture changes.
- Put framework-specific transformations in `packages/migrate_ai/adapters/`. Keep verification independent from patch generation and keep nontrivial acceptance checks in `tests/`.
- Use `make bootstrap`, `make lint`, and `make test` for a clean verification run. `make smoke` exercises the real FastAPI example using both locked environments.
- The current execution path accepts only the bundled trusted fixture. Keep arbitrary repository analysis static until an appropriate runner and its release gates exist.
- Model providers require verified free-tier eligibility and explicit data authorization. Keep provider credentials, private repositories, and generated job data outside source control.
