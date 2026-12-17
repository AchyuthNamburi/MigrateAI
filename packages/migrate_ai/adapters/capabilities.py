"""Versioned public migration paths and their current release status."""

from dataclasses import asdict, dataclass
from typing import Literal

PYDANTIC = "pydantic-v1-to-v2"
REACT = "react-18-to-19"
DJANGO = "django-42-to-52"
REACT_TARGET = "19.3.1"


@dataclass(frozen=True)
class Capability:
    id: str
    title: str
    ecosystem: str
    status: Literal["static_preview", "planned"]
    description: str
    guide: str = ""


AVAILABLE = (
    Capability(
        DJANGO,
        "Django 4.2 → 5.2",
        "Python",
        "static_preview",
        "Root requirements.txt and recognized timezone.utc imports. Includes upgrade checkpoints.",
        "https://docs.djangoproject.com/en/5.2/howto/upgrade-version/",
    ),
    Capability(
        PYDANTIC,
        "Pydantic 1 → 2",
        "Python / FastAPI",
        "static_preview",
        "Root requirements.txt and supported model serialization edits.",
        "https://docs.pydantic.dev/latest/migration/",
    ),
    Capability(
        REACT,
        "React 18 → 19",
        "JavaScript / TypeScript",
        "static_preview",
        "Eligible package.json projects and supported ReactDOM.render entry points.",
        "https://react.dev/blog/2024/04/25/react-19-upgrade-guide",
    ),
)

PLANNED = (
    ("python-310-to-312", "Python 3.10 → 3.12", "Python"),
    ("pandas-1-to-2", "Pandas 1 → 2", "Python"),
    ("next-version", "Next.js upgrades", "JavaScript / TypeScript"),
    ("node-version", "Node.js upgrades", "JavaScript / TypeScript"),
    ("express-version", "Express upgrades", "JavaScript / TypeScript"),
    ("angular-version", "Angular upgrades", "JavaScript / TypeScript"),
    ("vue-version", "Vue upgrades", "JavaScript / TypeScript"),
    ("java-version", "Java runtime upgrades", "Java"),
    ("spring-boot-version", "Spring Boot upgrades", "Java"),
    ("dotnet-version", ".NET and ASP.NET Core upgrades", ".NET"),
    ("flask-to-fastapi", "Flask → FastAPI", "Cross-framework"),
    ("angular-to-react", "Angular → React", "Cross-framework"),
    ("coordinated-components", "Coordinated monorepo upgrades", "Multiple ecosystems"),
)

REGISTRY = {capability.id: capability for capability in AVAILABLE}


def catalog() -> list[dict[str, str]]:
    planned = [
        Capability(id, title, ecosystem, "planned", "Adapter acceptance is pending.")
        for id, title, ecosystem in PLANNED
    ]
    return [asdict(path) for path in (*AVAILABLE, *planned)]
