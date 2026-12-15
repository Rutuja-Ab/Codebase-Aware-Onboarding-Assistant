"""Unit tests for query intent rules and reciprocal-rank fusion."""

import uuid

import pytest

from app.models.chunk import Chunk
from app.repositories.chunks import ChunkCandidate
from app.services.retrieval.fusion import reciprocal_rank_fusion
from app.services.retrieval.intent import (
    QueryIntent,
    classify_query_intent,
    source_type_weights,
)


def _candidate(source_type: str = "code") -> ChunkCandidate:
    chunk = Chunk(
        id=uuid.uuid4(),
        repo_id=uuid.uuid4(),
        state="published",
        source_type=source_type,
        chunk_index=0,
        chunking_method="ast",
        text="def f(): pass",
        content_hash=b"h",
        token_count=4,
    )
    return ChunkCandidate(chunk=chunk, score=0.5)


def test_history_classification() -> None:
    assert (
        classify_query_intent("What changes were made in previous commits?")
        == QueryIntent.HISTORY
    )
    assert classify_query_intent("Why was caching changed?") == QueryIntent.HISTORY


def test_structure_classification() -> None:
    assert (
        classify_query_intent("Explain the class and function structure")
        == QueryIntent.STRUCTURE
    )
    assert classify_query_intent("How does verify_session_token work?") == QueryIntent.STRUCTURE


def test_general_classification() -> None:
    assert classify_query_intent("Tell me about this repository") == QueryIntent.GENERAL


def test_source_type_weights() -> None:
    history_weights = source_type_weights(QueryIntent.HISTORY)
    assert history_weights["commit"] > history_weights["code"]
    assert history_weights["issue"] > history_weights["doc"]

    structure_weights = source_type_weights(QueryIntent.STRUCTURE)
    assert structure_weights["code"] > structure_weights["commit"]


def test_reciprocal_rank_fusion_multiple_channels() -> None:
    c1, c2, c3, c4 = _candidate(), _candidate(), _candidate(), _candidate()
    results = reciprocal_rank_fusion(
        {
            "vector": [c1, c2, c3],
            "keyword": [c2, c1, c4],
        }
    )

    scores = {item.chunk.id: item.score for item in results}
    assert len(results) == 4
    assert scores[c1.chunk.id] > scores[c3.chunk.id]
    assert scores[c2.chunk.id] > scores[c4.chunk.id]
    assert results[0].score >= results[1].score
    assert results[0].channel_ranks["vector"] in {1, 2}


def test_reciprocal_rank_fusion_applies_source_weights_and_validates_k() -> None:
    code_c = _candidate(source_type="code")
    commit_c = _candidate(source_type="commit")

    results = reciprocal_rank_fusion(
        {"vector": [code_c, commit_c]},
        source_weights=source_type_weights(QueryIntent.HISTORY),
    )
    assert results[0].chunk.id == commit_c.chunk.id

    with pytest.raises(ValueError):
        reciprocal_rank_fusion({"vector": [code_c]}, k=0)
