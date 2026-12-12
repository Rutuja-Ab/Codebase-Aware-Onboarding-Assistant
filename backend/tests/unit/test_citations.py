"""Unit tests for citation validation."""

from types import SimpleNamespace
from uuid import uuid4

from app.services.answering.citations import validate_citations


def create_chunk(
    file_path: str = "src/requests/sessions.py",
    qualified_symbol_name: str = "Session.request",
):
    return SimpleNamespace(
        id=uuid4(),
        source_type="code",
        file_path=file_path,
        start_line=10,
        end_line=25,
        qualified_symbol_name=qualified_symbol_name,
        symbol_name="request",
        text="    def request(self, method, url):\n        pass    ",
    )


def create_context():
    chunk1 = create_chunk()
    chunk2 = create_chunk(
        file_path="src/requests/models.py",
        qualified_symbol_name="Response.json",
    )

    context = SimpleNamespace(
        items=[
            SimpleNamespace(handle=1, chunk=chunk1),
            SimpleNamespace(handle=2, chunk=chunk2),
        ]
    )

    return context, chunk1, chunk2


def test_valid_handles_map_to_citations_without_duplicates():
    context, chunk1, chunk2 = create_context()

    answer = "Session uses [1] and Response handles JSON [2]. See [1] again."

    result = validate_citations(
        answer,
        context,
        repo_owner="psf",
        repo_name="requests",
        indexed_sha="abc123",
    )

    assert len(result.citations) == 2

    citation1 = result.citations[0]
    citation2 = result.citations[1]

    assert citation1.handle == 1
    assert citation1.chunk_id == chunk1.id
    assert citation1.file_path == "src/requests/sessions.py"
    assert citation1.start_line == 10
    assert citation1.end_line == 25
    assert citation1.symbol_name == "Session.request"
    assert citation1.github_url == (
        "https://github.com/psf/requests/blob/abc123/"
        "src/requests/sessions.py#L10-L25"
    )

    assert citation2.handle == 2
    assert citation2.chunk_id == chunk2.id
    assert citation2.symbol_name == "Response.json"

    assert result.dropped_handles == []
    assert result.partially_unsupported is False


def test_unknown_handles_are_removed_and_recorded():
    context, _, _ = create_context()

    answer = "The implementation uses [1] and another source [99]."

    result = validate_citations(answer, context)

    assert result.text == "The implementation uses [1] and another source ."
    assert result.dropped_handles == [99]
    assert len(result.citations) == 1
    assert result.partially_unsupported is True


def test_insufficient_evidence_is_not_partially_unsupported():
    context, _, _ = create_context()

    answer = "Insufficient evidence to answer this question."

    result = validate_citations(answer, context)

    assert result.insufficient_evidence is True
    assert result.partially_unsupported is False
    assert result.citations == []


def test_non_empty_answer_without_citations_is_partially_unsupported():
    context, _, _ = create_context()

    answer = "Session manages HTTP requests."

    result = validate_citations(answer, context)

    assert result.citations == []
    assert result.dropped_handles == []
    assert result.insufficient_evidence is False
    assert result.partially_unsupported is True
