"""The checkpointed LangGraph workflow for repository migration drafts."""

import json
import os
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from threading import Lock
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from migrate_ai.adapters.capabilities import REGISTRY
from migrate_ai.agents.checkpoints import CHECKPOINT_ENV, checkpoints
from migrate_ai.agents.reviewer import FreeReviewer, ReviewFacts, ReviewResult
from migrate_ai.domain import sha256
from migrate_ai.repository.archive import read_archive, write_archive
from migrate_ai.repository.github import RepositoryError, Snapshot
from migrate_ai.repository.planning import detect_path, plan_members

ENGINE = "langgraph-v1"


def stable_json(data: dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


class AgentState(TypedDict, total=False):
    metadata: dict[str, str]
    selection: str
    review_requested: bool
    migration_id: str | None
    unsupported_reason: str | None
    draft: dict
    summary: dict
    released: bool


@dataclass
class AgentContext:
    snapshot: Snapshot
    reviewer: FreeReviewer | None
    output: bytes | None = None

    @cached_property
    def members(self):
        return read_archive(self.snapshot.archive)


def _discovery(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    migration, reason = detect_path(runtime.context.members, state["selection"])
    return {"migration_id": migration, "unsupported_reason": reason}


def _migration(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    members = runtime.context.members
    draft = plan_members(members, state["migration_id"], state["unsupported_reason"])
    return {"draft": draft.describe(members)}


def _review(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    draft = state["draft"]
    capability = REGISTRY.get(state["migration_id"])
    reviewer = runtime.context.reviewer
    if draft["reason"] or state["metadata"].get("visibility") == "private":
        result = ReviewResult(status="skipped")
    elif not state["review_requested"]:
        result = ReviewResult(status="not_requested")
    elif reviewer is None:
        result = ReviewResult(status="disabled")
    else:
        result = reviewer.review(
            ReviewFacts(
                migration=state["migration_id"],
                changed_files=len(draft["changes"]),
                source_edits=draft["edits"],
                manual_review_notices=len(draft["notices"]),
            )
        )
    summary = (
        state["metadata"]
        | draft
        | {
            "engine": ENGINE,
            "migration_id": state["migration_id"],
            "migration_title": capability.title if capability else None,
            "evidence_url": capability.guide if capability else None,
            "review": result.model_dump(mode="json"),
            "agent_stages": ["discovery", "migration", "review"],
        }
    )
    summary["plan_digest"] = sha256(stable_json(summary).encode())
    return {"summary": summary}


def _approval(state: AgentState) -> dict:
    digest = state["summary"]["plan_digest"]
    approval = interrupt({"kind": "approve_migration", "plan_digest": digest})
    if approval != digest:
        raise RepositoryError(
            "stale_plan", "Approve the exact digest shown in the migration plan.", 409
        )
    return {}


def _render(state: AgentState, context: AgentContext) -> bytes:
    snapshot = context.snapshot
    summary = state["summary"]
    if sha256(snapshot.archive) != summary["source_sha256"]:
        raise RepositoryError(
            "stale_plan", "The source no longer matches the approved snapshot.", 409
        )
    draft = plan_members(context.members, state["migration_id"])
    if draft.reason or draft.describe(context.members)["changes"] != summary["changes"]:
        raise RepositoryError(
            "stale_plan", "The proposed edits changed. Analyze the repository again.", 409
        )
    return write_archive(
        f"{snapshot.repository.split('/')[-1]}-migrated", context.members, draft.changes
    )


def _verify(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    runtime.context.output = _render(state, runtime.context)
    return {"released": True}


def _graph(saver):
    graph = StateGraph(AgentState, context_schema=AgentContext)
    graph.add_node("discovery_agent", _discovery)
    graph.add_node("migration_agent", _migration)
    graph.add_node("review_agent", _review)
    graph.add_node("human_approval", _approval)
    graph.add_node("static_verification", _verify)
    graph.add_edge(START, "discovery_agent")
    graph.add_edge("discovery_agent", "migration_agent")
    graph.add_edge("migration_agent", "review_agent")
    graph.add_conditional_edges(
        "review_agent",
        lambda state: END if state["draft"]["reason"] else "human_approval",
        [END, "human_approval"],
    )
    graph.add_edge("human_approval", "static_verification")
    graph.add_edge("static_verification", END)
    return graph.compile(checkpointer=saver)


class AgentWorkflow:
    def __init__(self, database: Path, reviewer: FreeReviewer | None = None):
        self.local = database.with_suffix(".checkpoints.sqlite3")
        self.dsn = os.getenv(CHECKPOINT_ENV) or None
        self.reviewer = reviewer
        self._locks = [Lock() for _ in range(16)]

    @staticmethod
    def _config(job_id: str) -> dict:
        return {"configurable": {"thread_id": job_id}, "recursion_limit": 12}

    def plan(
        self, snapshot: Snapshot, metadata: dict, selection: str, review_requested: bool
    ) -> dict:
        initial: AgentState = {
            "metadata": metadata,
            "selection": selection,
            "review_requested": review_requested,
        }
        with tracing_context(enabled=False), checkpoints(self.local, self.dsn) as saver:
            graph = _graph(saver)
            config = self._config(metadata["id"])
            saved = graph.get_state(config)
            prior = saved.values
            if prior and any(prior.get(key) != value for key, value in initial.items()):
                raise RepositoryError(
                    "stale_plan", "The migration inputs no longer match the saved workflow.", 409
                )
            if prior.get("summary") and (
                not saved.next or any(task.interrupts for task in saved.tasks)
            ):
                return prior["summary"]
            state = graph.invoke(
                None if prior else initial,
                config,
                context=AgentContext(snapshot, self.reviewer),
                durability="sync",
            )
        return state["summary"]

    def release(self, job_id: str, snapshot: Snapshot, digest: str) -> bytes:
        context = AgentContext(snapshot, self.reviewer)
        config = self._config(job_id)
        lock = self._locks[int(job_id[0], 16)]
        with lock, tracing_context(enabled=False), checkpoints(self.local, self.dsn) as saver:
            graph = _graph(saver)
            saved = graph.get_state(config)
            state: AgentState = saved.values
            if state.get("summary", {}).get("plan_digest") != digest:
                raise RepositoryError(
                    "stale_plan",
                    "No matching workflow checkpoint was found for this approval.",
                    409,
                )
            if state.get("released"):
                return _render(state, context)
            if saved.next == ("human_approval",):
                result = graph.invoke(
                    Command(resume=digest), config, context=context, durability="sync"
                )
            elif saved.next == ("static_verification",):
                result = graph.invoke(None, config, context=context, durability="sync")
            else:
                raise RepositoryError(
                    "approval_required", "The workflow is not awaiting this approval.", 409
                )
            if not result.get("released") or context.output is None:
                raise RepositoryError(
                    "verification_failed", "The static export could not be verified.", 409
                )
            return context.output

    def forget(self, job_ids: list[str]) -> None:
        if job_ids:
            with checkpoints(self.local, self.dsn) as saver:
                for job_id in job_ids:
                    saver.delete_thread(job_id)
