# Threat model for the local demo

The CLI and dashboard run under the developer's OS account. The package, bundled application, independent contract, Python interpreters, and locked dependencies are trusted inputs. The SQLite database and export location belong to the same local user.

| Risk | Current control |
| --- | --- |
| Project source executing during inspection | The scanner parses a size-limited UTF-8 `.py` file and reports possible edits. The CLI has no arbitrary source execution option. |
| An approval being used for different code | Approval requires the exact plan digest. Before running, the CLI regenerates the trusted fixture plan and compares source, candidate, contract, dependency locks, and patch through that digest. |
| A failed or absent check being marked verified | Execution distinguishes failed checks and unavailable environments. Export requires the verified state. |
| Two processes recording conflicting progress | The job update and event append share one SQLite transaction. Changes use the previously observed status and event count. |
| Verification inheriting application secrets | The child process receives a minimal environment and runs the fixture from a temporary directory with a fixed contract and deadline. |
| Export overwriting an existing file | The CLI creates the patch at a new path using an atomic file link. |
| A GitHub URL reaching an unrelated destination | The dashboard accepts a public repository URL, constructs requests to GitHub's API host, and checks the codeload redirect before following it. |
| Archive traversal, conflicting filenames, or resource exhaustion | Intake bounds transfer and expansion size, rejects unsafe archive members, and reads source directly from the archive. No filesystem extraction happens in the service. |
| Browser-triggered local writes | The dashboard binds to loopback, restricts host headers, and rejects cross-origin POSTs. Diff and repository text render as text nodes. |
| Source or secrets reaching a model provider | The optional review receives only a registered migration ID and bounded counts. Operator configuration plus per-job opt-in is required. The model route is explicit and free-only. Hosted tracing is disabled for graph operations. |
| A resumed workflow releasing a different draft | A stored approval digest and source hash are checked against the graph checkpoint. Static verification regenerates the proposed edits and checks their hashes before writing the ZIP. |
| A stopped or expired worker publishing a result | The job and operation state share a transaction. The worker's lease token and deadline are checked when publishing, with cancellation or lease loss rolling back publication. |
| Private GitHub credentials leaving the API host or entering durable state | A local GitHub App requests a token for one allowlisted repository with read-only Contents scope. The codeload redirect carries only GitHub's download URL and receives no API Authorization header. The token and key stay out of job records, and private jobs skip cloud review. |
| A public visitor reading or changing another visitor's job | The preview assigns each browser a signed, expiring HTTPS cookie. Read, export, download, and cancel operations query the stored owner. An operation's owner reaches the worker from its leased database row. Public mutation requests require the exact hosted Origin and a valid session. |
| A public visitor using a local or paid feature | The hosted profile uses separate temporary storage, rejects configured PostgreSQL URLs, disables private repository and inference credentials, and closes direct local mutation routes. It uses smaller archive limits and database-backed admission limits. |

The single-operator access control checks the configured repository allowlist when opening a saved private job or ZIP. New private imports verify GitHub installation authorization. Saved artifacts use the local allowlist and retention rules. User authentication, live installation validation, remote revocation handling, and tenant isolation are production gates.

A temporary directory and a deadline provide process hygiene for the trusted example. The subprocess still has the developer account's filesystem and network permissions. Repository execution, public access, tier isolation, cloud source transfer, and tenant boundaries require the controls and acceptance tests in sections 10–12 and 16 of the [master plan](../MIGRATE_AI_V2_MASTER_PLAN.md).
