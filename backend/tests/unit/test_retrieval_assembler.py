"""Unit tests for context assembly deduplication, token budget, and trace."""

import uuid

from app.models.chunk import Chunk
from app.services.retrieval.assembler import assemble_context
from app.services.retrieval.fusion import FusedChunk


def _fake_chunk(
    *,
    file_path: str | None = "src/a.py",
    start_line: int | None = 1,
    end_line: int | None = 10,
    token_count: int = 50,
    source_type: str = "code",
) -> Chunk:
    return Chunk(
        id=uuid.uuid4(),
        repo_id=uuid.uuid4(),
        state="published",
        source_type=source_type,
        chunk_index=0,
        chunking_method="ast",
        text="def f(): pass",
        content_hash=b"hash",
        token_count=token_count,
        file_path=file_path,
        start_line=start_line,
        end_line=end_line,
    )


def test_assemble_context_deduplicates_overlaps_and_duplicate_ids() -> None:
    c1 = _fake_chunk(file_path="src/a.py", start_line=1, end_line=20, token_count=40)
    c_overlap = _fake_chunk(file_path="src/a.py", start_line=15, end_line=30, token_count=40)
    c2 = _fake_chunk(file_path="src/a.py", start_line=21, end_line=35, token_count=40)

    assembled = assemble_context(
        [
            FusedChunk(chunk=c1, score=0.9, channel_ranks={"vector": 1}),
            FusedChunk(chunk=c1, score=0.8, channel_ranks={"keyword": 1}),
            FusedChunk(chunk=c_overlap, score=0.7, channel_ranks={"vector": 2}),
            FusedChunk(chunk=c2, score=0.6, channel_ranks={"symbol": 1}),
        ],
        query="test",
        intent="structure",
        token_budget=200,
        channel_counts=(2, 1, 1),
    )

    assert [item.chunk.id for item in assembled.items] == [c1.id, c2.id]
    assert [item.handle for item in assembled.items] == [1, 2]
    assert assembled.total_tokens == 80
    assert assembled.trace.vector_candidates == 2
    assert len(assembled.trace.selected_chunks) == 2
    assert "text" not in assembled.trace.selected_chunks[0]


def test_assemble_context_respects_token_budget() -> None:
    c1 = _fake_chunk(file_path="a.py", start_line=1, end_line=5, token_count=60)
    c2 = _fake_chunk(file_path="b.py", start_line=1, end_line=5, token_count=60)

    assembled = assemble_context(
        [
            FusedChunk(chunk=c1, score=0.9, channel_ranks={"vector": 1}),
            FusedChunk(chunk=c2, score=0.8, channel_ranks={"vector": 2}),
        ],
        query="budget",
        intent="general",
        token_budget=100,
    )

    assert [item.chunk.id for item in assembled.items] == [c1.id]
    assert assembled.total_tokens == 60
