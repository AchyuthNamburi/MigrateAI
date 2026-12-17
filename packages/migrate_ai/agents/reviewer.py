"""A bounded, optional cloud reviewer over migration facts only."""

import os
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Literal

import httpx
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ConfigDict, Field

CHECKS = Literal[
    "install_dependencies",
    "run_regression_tests",
    "review_serialization",
    "review_rendering",
    "review_unhandled_patterns",
]
FREE_MODEL = re.compile(r"[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*:free")
PROVIDER = re.compile(r"[a-z0-9][a-z0-9._/-]{0,100}")
OPENROUTER = "https://openrouter.ai/api/v1"

PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You review a proposed migration using only the structured facts provided. Rank the useful checklist items. Never claim that tests ran or that the migration is safe. You have no tools.",
        ),
        ("human", "Migration facts: {facts}"),
    ]
)


class ReviewFacts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    migration: Literal["pydantic-v1-to-v2", "react-18-to-19", "django-42-to-52"]
    changed_files: int = Field(ge=1, le=100)
    source_edits: int = Field(ge=0)
    manual_review_notices: int = Field(ge=0, le=20)


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    checks: list[CHECKS] = Field(min_length=1, max_length=3)


class ReviewResult(BaseModel):
    status: Literal["completed", "disabled", "not_requested", "unavailable", "skipped"]
    checks: list[CHECKS] = Field(default_factory=list)
    model: str | None = None


@dataclass(frozen=True)
class FreeReviewer:
    api_key: str = field(repr=False)
    model: str
    provider: str
    transport: httpx.BaseTransport | None = None

    @classmethod
    def from_environment(cls) -> "FreeReviewer | None":
        key = os.getenv("MIGRATE_AI_OPENROUTER_API_KEY", "")
        model = os.getenv("MIGRATE_AI_OPENROUTER_MODEL", "")
        provider = os.getenv("MIGRATE_AI_OPENROUTER_PROVIDER", "")
        if (
            key
            and FREE_MODEL.fullmatch(model)
            and PROVIDER.fullmatch(provider)
            and os.getenv("MIGRATE_AI_FREE_ACCOUNT_VERIFIED") == "yes"
        ):
            return cls(key, model, provider)
        return None

    def review(self, facts: ReviewFacts) -> ReviewResult:
        if not FREE_MODEL.fullmatch(self.model) or not PROVIDER.fullmatch(self.provider):
            return ReviewResult(status="disabled")
        try:
            with httpx.Client(
                timeout=httpx.Timeout(9, connect=4),
                trust_env=False,
                follow_redirects=False,
                transport=self.transport,
            ) as client:
                models = client.get(f"{OPENROUTER}/models")
                models.raise_for_status()
                match = next(
                    (item for item in models.json()["data"] if item["id"] == self.model), None
                )
                if not self._approved_listing(match):
                    return ReviewResult(status="unavailable")
                messages = PROMPT.format_messages(facts=facts.model_dump_json())
                response = client.post(
                    f"{OPENROUTER}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": self.model,
                        "max_tokens": 192,
                        "messages": [
                            {
                                "role": "system" if message.type == "system" else "user",
                                "content": message.content,
                            }
                            for message in messages
                        ],
                        "provider": {
                            "only": [self.provider],
                            "allow_fallbacks": False,
                            "require_parameters": True,
                            "data_collection": "deny",
                            "max_price": {"prompt": 0, "completion": 0, "request": 0},
                        },
                        "response_format": {
                            "type": "json_schema",
                            "json_schema": {
                                "name": "migration_review",
                                "strict": True,
                                "schema": ReviewDecision.model_json_schema(),
                            },
                        },
                    },
                )
                response.raise_for_status()
                body = response.json()
                choice = body["choices"][0]
                if body.get("model") != self.model or choice.get("finish_reason") != "stop":
                    return ReviewResult(status="unavailable")
                decision = ReviewDecision.model_validate_json(choice["message"]["content"])
                return ReviewResult(
                    status="completed",
                    checks=list(dict.fromkeys(decision.checks)),
                    model=self.model,
                )
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, InvalidOperation):
            return ReviewResult(status="unavailable")

    @staticmethod
    def _approved_listing(model: dict | None) -> bool:
        if not model or not {"response_format", "structured_outputs"}.intersection(
            model.get("supported_parameters", [])
        ):
            return False
        prices = model["pricing"]
        return {"prompt", "completion"} <= prices.keys() and all(
            Decimal(str(value)).is_zero() for value in prices.values()
        )
