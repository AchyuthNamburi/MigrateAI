# Requirements traceability

The IDs refer to section 20 of the [master plan](../MIGRATE_AI_V2_MASTER_PLAN.md). Local evidence applies to the bundled fixture. Release requirements stay open until their full acceptance gates pass.

| IDs | Current evidence | Open work |
| --- | --- | --- |
| R01, R11 | One Pydantic AST rule and a FastAPI example in `adapters/pydantic_v2.py` and `tests/test_pydantic_v2.py`. | Version detection, repository analysis, capability registry, and additional adapters. |
| R02, R03, R06–R10 | The local path uses deterministic code and open-source Python packages. | Free-only provider policy, registry, usage accounting, model calls, retries, cache, and live tests. |
| R04, R05 | Typed local plan and check results in `domain.py`. | LangChain integrations, LangGraph state, subgraphs, typed handoffs, and durable interrupts. |
| R12 | The plan includes a version-specific migration-guide link. | Curated evidence index, provenance storage, retrieval, and evaluation. |
| R13, R14, R23 | `store.py`, `workflow.py`, and `tests/test_workflow.py` cover persisted approval, stale inputs, concurrent writes, and retry after unavailable verification. | PostgreSQL, outbox, leases, crash reconciliation, repair, rollback, cancellation, and backpressure. |
| R15 | Independent HTTP contract in `fixtures/fastapi_contract.py` runs against both actual dependency versions. `tests/test_cli.py` verifies the gate and patch. | Repository-wide checks, security scans, broader behavior fixtures, and measured gates. |
| R16–R19 | The executable fixture is bundled. Verification has a fixed command, bounded duration, and minimal environment. | Execution isolation, tool permissions, redaction and deletion, credential security, and tenant authorization. |
| R20, R21 | Local CLI with structured results. | MCP, HTTP API, SSE, and the dashboard. |
| R22 | Digest-based approval and verified Git patch export. | ZIP and standalone reports, GitHub permissions, draft PR publication, and reconciliation. |
| R24, R25 | Local job events and deterministic acceptance checks. | Telemetry, dashboards, benchmarks, and evaluation reporting. |
| R26, R27 | uv lockfiles, local Make targets, and a CI workflow. | Hosted CI results, release artifacts, SBOM, deployment profiles, and backup or restore drills. |
| R28 | Scope, decisions, actual evidence, and gaps are listed in [implementation status](IMPLEMENTATION_STATUS.md). | Keep the public capability matrix and release evidence current as support grows. |

The second checkpoint adds commit-pinned public GitHub import, bounded in-memory archive handling, a review dashboard, and full repository ZIP export. `tests/test_repository_dashboard.py` maps to R01, R11, R14–R16, R21, and R22. The tests cover only the local public-source/static profile for those requirements.

The third checkpoint adds the React static adapter and the capability registry for R01 and R11. `agents/workflow.py` and `tests/test_agent_workflow.py` add concrete LangGraph, approval, and restart evidence for R04, R05, R14, and R22. `agents/reviewer.py` and its mocked provider tests cover a free-only route and typed advisory output for R02, R03, R06, and R09. Live inference and the remaining production verification obligations are open.

`repository/operations.py`, `repository/worker.py`, and `tests/test_operations.py` add queue recovery, cancellation, and concurrent worker evidence for R14, R21, and R23. The staged Django and Chrome React contracts extend fixture evidence for R01 and R15. `tests/test_private_github.py` exercises the single-operator GitHub App flow for R18 and R19 against mock GitHub responses. Live repository authorization and public tenant isolation remain open.
