"""Reciprocal-Rank Fusion (RRF) across retrieval channels."""

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.models.chunk import Chunk
from app.repositories.chunks import ChunkCandidate

DEFAULT_RRF_K = 60


@dataclass(frozen=True, slots=True)
class FusedChunk:
    """Published chunk scored by reciprocal-rank fusion across channels."""

    chunk: Chunk
    score: float
    channel_ranks: dict[str, int]


def reciprocal_rank_fusion(
    ranked_channels: Mapping[str, Sequence[ChunkCandidate]],
    *,
    k: int = DEFAULT_RRF_K,
    channel_weights: Mapping[str, float] | None = None,
    source_weights: Mapping[str, float] | None = None,
) -> list[FusedChunk]:
    """Combine multiple ranked candidate channels using weighted RRF without score calibration."""
    if k <= 0:
        raise ValueError("k must be greater than zero")

    scores: dict[uuid.UUID, float] = defaultdict(float)
    chunks_by_id: dict[uuid.UUID, Chunk] = {}
    ranks_by_id: dict[uuid.UUID, dict[str, int]] = defaultdict(dict)

    for channel_name, candidates in ranked_channels.items():
        ch_weight = channel_weights.get(channel_name, 1.0) if channel_weights else 1.0
        for rank, candidate in enumerate(candidates, start=1):
            chunk = candidate.chunk
            src_weight = source_weights.get(chunk.source_type, 1.0) if source_weights else 1.0
            scores[chunk.id] += (ch_weight * src_weight) / (k + rank)
            chunks_by_id[chunk.id] = chunk
            ranks_by_id[chunk.id][channel_name] = rank

    ordered_ids = sorted(scores.keys(), key=lambda cid: (-scores[cid], str(cid)))
    return [
        FusedChunk(
            chunk=chunks_by_id[cid],
            score=scores[cid],
            channel_ranks=ranks_by_id[cid],
        )
        for cid in ordered_ids
    ]
