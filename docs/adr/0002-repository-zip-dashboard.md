# 0002. Review and export public repository snapshots locally

Status **Accepted for the public GitHub ZIP checkpoint**

The dashboard and JSON API use the existing Python process and dependency lock. The browser interface is same-origin HTML, CSS, and JavaScript. This serves the requested workflow while the Next.js toolchain in the master plan remains pending. GitHub imports require a public URL and run against a commit resolved through the REST API. The server bounds archive sizes, accepts the archive redirect through GitHub's codeload host, and uses no credential for import. [GitHub repository contents and archive endpoints](https://docs.github.com/en/rest/repos/contents#download-a-repository-archive-zip).

The service reads ZIP data without filesystem extraction and rejects paths that would be unsafe or ambiguous when extracted. A local SQLite record keeps the immutable snapshot and the reviewed file diffs. Approval covers the commit, snapshot digest, and content changes. On export the service reapplies the same static rules and prepares a ZIP with all regular files from the snapshot. No repository code runs in this workflow.

The current adapter focuses on direct Pydantic v1 declarations in `requirements.txt` and a limited serialization codemod. Verification of arbitrary dependencies and application behavior needs an isolated runner. The UI labels exported repositories as static drafts and routes lockfiles or conflicting dependency declarations to manual review. [Pydantic migration guide](https://docs.pydantic.dev/latest/migration/#changes-to-pydanticbasemodel), [FastAPI migration guide](https://fastapi.tiangolo.com/how-to/migrate-from-pydantic-v1-to-pydantic-v2/).
