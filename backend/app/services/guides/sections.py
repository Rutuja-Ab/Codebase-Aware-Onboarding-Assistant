"""Fixed six-section specification for repository onboarding guides (FR-6.1)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GuideSectionSpec:
    """Retrieval profile and prompt objective for one onboarding guide section."""

    key: str
    title: str
    objective: str
    retrieval_query: str
    source_types: tuple[str, ...]


GUIDE_SECTIONS: tuple[GuideSectionSpec, ...] = (
    GuideSectionSpec(
        key="overview",
        title="Project overview",
        objective=(
            "Summarize what the project does, its core problem domain, and main capabilities "
            "based on documentation and top-level modules."
        ),
        retrieval_query="README overview purpose architecture problem features introduction",
        source_types=("doc", "code"),
    ),
    GuideSectionSpec(
        key="architecture",
        title="Architecture and directory map",
        objective=(
            "Describe the repository's directory layout, architectural layers, and how data or "
            "control flows between components."
        ),
        retrieval_query="architecture directory structure layers pipeline workflow modules",
        source_types=("doc", "code"),
    ),
    GuideSectionSpec(
        key="key_modules",
        title="Key modules",
        objective=(
            "List key modules, classes, entry points, and how they relate to one another "
            "using exact file paths and symbol names."
        ),
        retrieval_query="main entry point class handler service router core module implementation",
        source_types=("code",),
    ),
    GuideSectionSpec(
        key="build_run_test",
        title="How to build, run, and test",
        objective=(
            "Document exact build, setup, execution, and test commands ONLY if explicitly present "
            "in the repository; otherwise state insufficient evidence."
        ),
        retrieval_query="install setup build run test pytest compose requirements dependencies",
        source_types=("doc", "code"),
    ),
    GuideSectionSpec(
        key="contributing",
        title="Where to start contributing",
        objective=(
            "Point out beginner-friendly issues, active areas, or contribution guidelines found "
            "in issues, PRs, or docs; state insufficient evidence if none exist."
        ),
        retrieval_query="contributing guide good first issue bug roadmap refactor pull request",
        source_types=("issue", "pr", "doc", "commit"),
    ),
    GuideSectionSpec(
        key="glossary",
        title="Glossary",
        objective=(
            "Define repository-specific domain terms, core data entities, and configuration concepts "
            "found in code or docs."
        ),
        retrieval_query="model schema config class enum terminology definition domain concept",
        source_types=("doc", "code"),
    ),
)
