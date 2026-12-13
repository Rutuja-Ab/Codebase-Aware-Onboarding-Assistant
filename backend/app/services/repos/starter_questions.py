"""Deterministic starter-question generation from repo structure (API §7.8)."""

import uuid
from collections import Counter

from sqlalchemy.orm import Session

from app.repositories.chunks import get_repo_structure_summary
from app.services.auth.identity import CallerIdentity, authorize_repo_read

_MAX_STARTER_QUESTIONS = 5


def build_starter_questions(
    session: Session,
    *,
    repo_id: uuid.UUID,
    caller: CallerIdentity,
) -> list[str]:
    """Return 3-5 repository-tailored starter questions without invoking an LLM."""
    repo = authorize_repo_read(session, repo_id=repo_id, caller=caller, allow_sample=True)
    structure = get_repo_structure_summary(session, repo_id=repo.id)
    repo_label = f"{repo.github_owner}/{repo.github_name}"

    items: list[str] = []

    top_dirs = Counter(
        path.split("/", 1)[0]
        for path in structure.file_paths
        if "/" in path
    )
    readme_path = next(
        (path for path in structure.file_paths if path.lower().endswith("readme.md")),
        None,
    )

    if readme_path:
        items.append(
            f"What is the overall architecture and purpose of {repo_label} based on {readme_path}?"
        )
    else:
        items.append(f"What is the high-level architecture of {repo_label}?")

    if top_dirs:
        primary_dir, _ = top_dirs.most_common(1)[0]
        items.append(
            f"What are the main modules and responsibilities inside the `{primary_dir}/` directory?"
        )
    elif structure.file_paths:
        items.append(
            f"How does `{structure.file_paths[0]}` work and what are its main entry points?"
        )

    code_paths = [
        path
        for path in structure.file_paths
        if not path.lower().endswith((".md", ".rst", ".txt"))
    ]
    if code_paths:
        sample_file = code_paths[0]
        items.append(f"Walk through the key functions or classes defined in `{sample_file}`.")
    else:
        items.append(f"How is {repo_label} structured and where are its main entry points?")

    if structure.has_commits:
        items.append(f"What recent changes or refactors appear in {repo_label}'s commit history?")

    if structure.has_issues_or_prs and len(items) < _MAX_STARTER_QUESTIONS:
        items.append(f"What recurring themes or bugs appear in {repo_label}'s issues and PRs?")

    if len(items) < 3:
        items.append(f"How are configuration, errors, or tests organized in {repo_label}?")

    return items[:_MAX_STARTER_QUESTIONS]
