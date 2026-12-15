"""Hybrid retrieval orchestrator combining vector, keyword, and symbol channels."""

import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.core.errors import ErrorCode, ValidationDomainError
from app.providers.embeddings.base import EmbeddingClient
from app.repositories.chunks import (
    get_linked_cpp_chunks,
    search_chunks_keyword,
    search_chunks_symbol,
    search_chunks_vector,
)
from app.services.retrieval.assembler import AssembledContext, assemble_context
from app.services.retrieval.fusion import DEFAULT_RRF_K, FusedChunk, reciprocal_rank_fusion
from app.services.retrieval.intent import classify_query_intent, source_type_weights

_CPP_LINK_SEED_LIMIT = 5


def retrieve_context(
    session: Session,
    *,
    repo_id: uuid.UUID,
    query: str,
    embedder: EmbeddingClient,
    top_k_vector: int = 20,
    top_k_keyword: int = 20,
    top_k_symbol: int = 20,
    context_token_budget: int = 6000,
    rrf_k: int = DEFAULT_RRF_K,
    source_types: Sequence[str] | None = None,
    path_prefix: str | None = None,
) -> AssembledContext:
    """Run hybrid retrieval over published chunks of repo_id and assemble bounded context."""
    cleaned_query = query.strip()
    if not cleaned_query:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Search query must not be empty.",
        )

    query_embedding = embedder.embed_query(cleaned_query)
    intent = classify_query_intent(cleaned_query)
    weights = source_type_weights(intent)

    vector_hits = search_chunks_vector(
        session,
        repo_id=repo_id,
        query_embedding=query_embedding,
        top_k=top_k_vector,
        source_types=source_types,
        path_prefix=path_prefix,
    )
    keyword_hits = search_chunks_keyword(
        session,
        repo_id=repo_id,
        query_text=cleaned_query,
        top_k=top_k_keyword,
        source_types=source_types,
        path_prefix=path_prefix,
    )
    symbol_hits = search_chunks_symbol(
        session,
        repo_id=repo_id,
        query_text=cleaned_query,
        top_k=top_k_symbol,
        source_types=source_types,
        path_prefix=path_prefix,
    )

    fused = reciprocal_rank_fusion(
        {
            "vector": vector_hits,
            "keyword": keyword_hits,
            "symbol": symbol_hits,
        },
        k=rrf_k,
        source_weights=weights,
    )

    cpp_seeds = [
        entry.chunk for entry in fused[:_CPP_LINK_SEED_LIMIT] if entry.chunk.language == "cpp"
    ]
    if cpp_seeds:
        linked_map = get_linked_cpp_chunks(
            session,
            repo_id=repo_id,
            seed_chunks=cpp_seeds,
            source_types=source_types,
            path_prefix=path_prefix,
        )
        expanded: list[FusedChunk] = []
        for entry in fused:
            expanded.append(entry)
            for idx, linked_chunk in enumerate(linked_map.get(entry.chunk.id, []), start=1):
                expanded.append(
                    FusedChunk(
                        chunk=linked_chunk,
                        score=entry.score * (1.0 - 0.01 * idx),
                        channel_ranks={"linked_cpp": idx},
                    )
                )
        fused = expanded

    return assemble_context(
        fused,
        query=cleaned_query,
        intent=intent.value,
        token_budget=context_token_budget,
        channel_counts=(len(vector_hits), len(keyword_hits), len(symbol_hits)),
    )
