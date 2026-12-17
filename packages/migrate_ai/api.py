"""Local dashboard and JSON endpoints for public GitHub repository migrations."""

import asyncio
import os
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore, Event, Thread
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from migrate_ai.adapters.capabilities import PYDANTIC, REGISTRY, catalog
from migrate_ai.agents.checkpoints import CHECKPOINT_ENV
from migrate_ai.agents.reviewer import FreeReviewer, ReviewResult
from migrate_ai.public_preview import COOKIE, PREVIEW_ARCHIVE_BYTES, SESSION_SECONDS, PublicPreview
from migrate_ai.repository.database import DATABASE_ENV
from migrate_ai.repository.github import GitHubSnapshots, RepositoryError, parse_url
from migrate_ai.repository.jobs import RepositoryJobs
from migrate_ai.repository.operations import OperationQueue
from migrate_ai.repository.planning import example_snapshot
from migrate_ai.repository.worker import DEFAULT_DB, MigrationWorker

WEB = Path(__file__).with_name("web")
PREFIX = "/api/v1/repository-migrations"
OPERATIONS = "/api/v1/migration-operations"


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    repository_url: str = Field(min_length=1, max_length=256)
    ref: str | None = Field(default=None, max_length=200)
    migration_id: str = Field(default="auto", max_length=60, pattern=r"^[a-z0-9-]+$")
    ai_review: bool = False


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class ImportOperation(ImportRequest):
    kind: Literal["import"]


class ExampleOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["example"]
    migration_id: str = Field(default=PYDANTIC, max_length=60)
    ai_review: bool = False


class ExportOperation(ApproveRequest):
    kind: Literal["export"]
    job_id: UUID


OperationRequest = Annotated[
    ImportOperation | ExampleOperation | ExportOperation, Field(discriminator="kind")
]


class OperationDetail(BaseModel):
    id: UUID
    kind: Literal["import", "example", "export"]
    state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    created_at: str
    updated_at: str
    next_attempt_at: str | None
    attempt: int
    job_id: UUID | None
    error_code: str | None
    error_message: str | None


class JobOverview(BaseModel):
    id: UUID
    repository: str
    ref: str
    commit: str
    created_at: str
    file_count: int
    state: Literal["review", "exported", "unsupported"]
    visibility: Literal["public", "private"] = "public"


class FileChange(BaseModel):
    path: str
    additions: int
    deletions: int
    diff: str
    truncated: bool
    sha256: str


class JobDetail(JobOverview):
    python_count: int
    edits: int
    changes: list[FileChange]
    detected: list[str]
    notices: list[str]
    reason: str | None
    source_sha256: str
    plan_digest: str
    verification: Literal["static_only"]
    engine: str | None = None
    migration_id: str | None = None
    migration_title: str | None = None
    evidence_url: str | None = None
    review: ReviewResult | None = None
    agent_stages: list[str] = Field(default_factory=list)


class JobHistory(BaseModel):
    jobs: list[JobOverview]


def create_app(
    database: Path = DEFAULT_DB,
    snapshots: GitHubSnapshots | None = None,
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost"),
    embedded_worker: bool | None = None,
    preview: PublicPreview | None = None,
) -> FastAPI:
    if preview and (os.getenv(DATABASE_ENV) or os.getenv(CHECKPOINT_ENV)):
        raise ValueError(
            "The public preview requires isolated temporary storage without a database URL."
        )
    if preview and snapshots is not None and snapshots.app is not None:
        raise ValueError("Private repository access cannot be enabled in the public preview.")
    github = (
        snapshots
        if snapshots is not None
        else (
            GitHubSnapshots(max_archive_bytes=PREVIEW_ARCHIVE_BYTES)
            if preview
            else GitHubSnapshots.from_environment()
        )
    )
    capacity = BoundedSemaphore(2)
    reviewer = None if preview else FreeReviewer.from_environment()

    @lru_cache(maxsize=1)
    def store() -> RepositoryJobs:
        return RepositoryJobs(
            database,
            reviewer,
            permits_private=github.permits_private,
            public_preview=preview is not None,
        )

    @lru_cache(maxsize=1)
    def queue() -> OperationQueue:
        return OperationQueue(database, public_preview=preview is not None)

    @asynccontextmanager
    async def lifespan(_application: FastAPI):
        use_embedded = (
            embedded_worker
            if embedded_worker is not None
            else bool(preview) or os.getenv("MIGRATE_AI_WORKER_MODE", "embedded") == "embedded"
        )
        if not use_embedded:
            yield
            return
        stop = Event()
        worker = MigrationWorker(queue(), store(), github)
        thread = Thread(target=worker.run, args=(stop,), name="migration-worker", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            await asyncio.to_thread(thread.join, 40)

    application = FastAPI(
        title="Migrate AI V2",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if preview else "/docs",
        redoc_url=None if preview else "/redoc",
        openapi_url=None if preview else "/openapi.json",
    )
    application.add_middleware(
        TrustedHostMiddleware, allowed_hosts=(preview.host,) if preview else allowed_hosts
    )

    @application.middleware("http")
    async def local_policy(request: Request, call_next):
        data_route = request.url.path.startswith((PREFIX, OPERATIONS))
        owner = preview.owner(request.cookies.get(COOKIE)) if preview else ""
        new_cookie = None
        if request.method == "POST":
            origin = request.headers.get("origin")
            permitted_origin = (
                preview.origin if preview else f"{request.url.scheme}://{request.url.netloc}"
            )
            if (preview or origin is not None) and origin != permitted_origin:
                return JSONResponse(
                    {"message": "Open the dashboard directly to change a migration."},
                    status_code=403,
                )
            if preview and not owner:
                return JSONResponse(
                    {"message": "Open the dashboard to start a browser session."}, status_code=401
                )
            size = request.headers.get("content-length")
            if preview and (size is None or "transfer-encoding" in request.headers):
                return JSONResponse(
                    {"message": "This request requires a content length."}, status_code=411
                )
            if size and (not size.isdecimal() or len(size) > 5 or int(size) > 16384):
                return JSONResponse({"message": "The request is too large."}, status_code=413)
        elif preview and owner is None and (request.url.path == "/" or data_route):
            new_cookie = preview.issue_cookie()
            owner = preview.owner(new_cookie)
        request.state.owner = owner or ""
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            )
        if data_route or (preview and request.url.path == "/"):
            response.headers["Cache-Control"] = "no-store"
        if preview:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        if new_cookie and response.status_code < 400:
            response.set_cookie(
                COOKIE,
                new_cookie,
                max_age=SESSION_SECONDS,
                httponly=True,
                secure=True,
                samesite="lax",
                path="/",
            )
        return response

    @application.exception_handler(RepositoryError)
    async def repository_error(_request: Request, error: RepositoryError):
        return JSONResponse({"code": error.code, "message": str(error)}, status_code=error.status)

    @application.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(WEB / "index.html")

    application.mount("/assets", StaticFiles(directory=WEB), name="dashboard-assets")

    @application.get("/health/live")
    def health():
        return {"status": "ok"}

    @application.get("/health/ready")
    def readiness():
        try:
            queue().recent(owner="#readiness")
            store().list(owner="#readiness")
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ready"}

    @application.get("/api/v1/capabilities")
    def capabilities():
        return {
            "paths": catalog(),
            "cloud_review_configured": reviewer is not None,
            "background_operations": True,
            "private_import_configured": github.app is not None,
            "public_preview": preview is not None,
        }

    @application.post(OPERATIONS, status_code=202, response_model=OperationDetail)
    def enqueue_operation(body: OperationRequest, request: Request, response: Response):
        if isinstance(body, ExportOperation):
            store().approve(str(body.job_id), body.plan_digest, owner=request.state.owner)
        elif isinstance(body, ImportOperation):
            parse_url(body.repository_url)
            if body.migration_id != "auto" and body.migration_id not in REGISTRY:
                raise RepositoryError(
                    "unsupported_migration", "That migration adapter is not available yet.", 422
                )
        elif body.migration_id not in REGISTRY:
            raise RepositoryError(
                "unsupported_migration", "This migration example is not available yet.", 422
            )
        if preview and not isinstance(body, ExportOperation) and body.ai_review:
            raise RepositoryError(
                "preview_scope", "Cloud review is unavailable in the public preview.", 403
            )
        operation = queue().enqueue(
            body.kind, body.model_dump(mode="json", exclude={"kind"}), owner=request.state.owner
        )
        response.headers["Location"] = f"{OPERATIONS}/{operation['id']}"
        return operation

    @application.get(OPERATIONS, response_model=list[OperationDetail])
    def recent_operations(request: Request):
        return queue().recent(owner=request.state.owner)

    @application.get(f"{OPERATIONS}/{{operation_id}}", response_model=OperationDetail)
    def operation_status(operation_id: UUID, request: Request):
        return queue().get(str(operation_id), owner=request.state.owner)

    @application.post(f"{OPERATIONS}/{{operation_id}}/cancel", response_model=OperationDetail)
    def cancel_operation(operation_id: UUID, request: Request):
        return queue().cancel(str(operation_id), owner=request.state.owner)

    @application.get(PREFIX, response_model=JobHistory)
    def list_jobs(request: Request):
        return {"jobs": store().list(owner=request.state.owner)}

    def require_local() -> None:
        if preview:
            raise RepositoryError(
                "preview_operation_required",
                "Use a queued migration operation in the public preview.",
                404,
            )

    @application.post(PREFIX, status_code=201, response_model=JobDetail)
    def import_repository(body: ImportRequest):
        require_local()
        if body.migration_id != "auto" and body.migration_id not in REGISTRY:
            raise RepositoryError(
                "unsupported_migration", "That migration adapter is not available yet.", 422
            )
        if not capacity.acquire(blocking=False):
            raise RepositoryError(
                "busy", "Two repository analyses are already running. Try again shortly.", 429
            )
        try:
            return store().create(
                github.fetch(body.repository_url, body.ref), body.migration_id, body.ai_review
            )
        finally:
            capacity.release()

    @application.post(f"{PREFIX}/example", status_code=201, response_model=JobDetail)
    def import_example(
        migration_id: str = Query(default=PYDANTIC, max_length=60), ai_review: bool = False
    ):
        require_local()
        if migration_id not in REGISTRY:
            raise RepositoryError(
                "unsupported_migration", "This migration example is not available yet.", 422
            )
        return store().create(example_snapshot(migration_id), migration_id, ai_review)

    @application.get(f"{PREFIX}/{{job_id}}", response_model=JobDetail)
    def get_job(job_id: UUID, request: Request):
        return store().get(str(job_id), owner=request.state.owner)

    @application.post(f"{PREFIX}/{{job_id}}/approve", response_model=JobDetail)
    def approve(job_id: UUID, body: ApproveRequest):
        require_local()
        if not capacity.acquire(blocking=False):
            raise RepositoryError(
                "busy", "Other migrations are being processed. Try again shortly.", 429
            )
        try:
            return store().export(str(job_id), body.plan_digest)
        finally:
            capacity.release()

    @application.get(
        f"{PREFIX}/{{job_id}}/archive",
        response_class=Response,
        responses={200: {"content": {"application/zip": {}}}},
    )
    def archive(job_id: UUID, request: Request):
        filename, content = store().archive(str(job_id), owner=request.state.owner)
        return Response(
            content,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    return application


public = PublicPreview.from_environment()
app = create_app(
    database=Path(os.getenv("MIGRATE_AI_PREVIEW_DB", "/tmp/migrate-ai-preview/jobs.sqlite3"))
    if public
    else DEFAULT_DB,
    preview=public,
)
