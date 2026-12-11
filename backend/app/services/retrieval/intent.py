"""Query intent classification and source-type biasing rules (FR-4.5)."""

import re
from enum import StrEnum

from app.models.enums import SourceType


class QueryIntent(StrEnum):
    """Rule-based query intent categories."""

    HISTORY = "history"
    STRUCTURE = "structure"
    GENERAL = "general"


_HISTORY_PATTERN = re.compile(
    r"\b(?:why|when|who|history|previous|past|commit|commits|changed|change|"
    r"earlier|version|issue|issues|pr|prs|introduced|regression|fixed)\b"
)
_STRUCTURE_PATTERN = re.compile(
    r"\b(?:how\s+does|how\s+do|where\s+is|where\s+are|class|function|method|"
    r"module|architecture|structure|file|dependency|implementation|implement)\b"
)


def classify_query_intent(query: str) -> QueryIntent:
    """Classify a query into HISTORY, STRUCTURE, or GENERAL using simple rules."""
    text = query.lower()
    if _HISTORY_PATTERN.search(text):
        return QueryIntent.HISTORY
    if _STRUCTURE_PATTERN.search(text):
        return QueryIntent.STRUCTURE
    return QueryIntent.GENERAL


def source_type_weights(intent: QueryIntent) -> dict[str, float]:
    """Return per-source_type fusion multipliers matching DATABASE §3.6 source types."""
    if intent == QueryIntent.HISTORY:
        return {
            SourceType.CODE.value: 0.9,
            SourceType.DOC.value: 0.9,
            SourceType.COMMIT.value: 1.4,
            SourceType.ISSUE.value: 1.4,
            SourceType.PR.value: 1.4,
        }
    if intent == QueryIntent.STRUCTURE:
        return {
            SourceType.CODE.value: 1.3,
            SourceType.DOC.value: 1.2,
            SourceType.COMMIT.value: 0.8,
            SourceType.ISSUE.value: 0.8,
            SourceType.PR.value: 0.8,
        }
    return {source.value: 1.0 for source in SourceType}
