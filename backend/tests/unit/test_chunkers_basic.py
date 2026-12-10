"""Unit tests for fallback, markdown, naive chunkers, registry dispatch, and purity."""

import subprocess
import sys
from pathlib import Path

import pytest

from app.chunking.base import ChunkParseError, ChunkResult, estimate_tokens
from app.chunking.fallback import chunk_lines_with_overlap
from app.chunking.markdown import chunk_markdown
from app.chunking.naive import chunk_naive_fixed
from app.chunking.registry import chunk_file


def test_chunking_package_is_pure_no_db_or_provider_imports() -> None:
    backend_dir = Path(__file__).resolve().parents[2]
    code = (
        "import sys; "
        "import app.chunking.base, app.chunking.fallback, app.chunking.markdown, "
        "app.chunking.naive, app.chunking.registry; "
        "bad = [m for m in sys.modules if m.startswith(('sqlalchemy', 'app.db', 'app.models', "
        "'app.repositories', 'app.providers', 'app.api'))]; "
        "assert not bad, f'Forbidden imports: {bad}'"
    )
    res = subprocess.run(
        [sys.executable, "-c", code],
        cwd=backend_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_fallback_chunker_overlaps_lines_and_handles_long_line() -> None:
    content = "\n".join(f"line_{i} = {i}" for i in range(1, 13))
    result = chunk_lines_with_overlap(
        file_path="src/utils.txt",
        content=content,
        max_tokens=20,
        overlap_lines=2,
    )

    assert len(result.chunks) >= 2
    assert result.warnings == []
    assert all(c.chunking_method == "fallback" for c in result.chunks)
    assert all(c.text.startswith("# file: src/utils.txt\n") for c in result.chunks)
    assert result.chunks[0].start_line == 1
    assert result.chunks[-1].end_line == 12
    assert result.chunks[1].start_line <= result.chunks[0].end_line

    huge_line = "x" * 200
    long_res = chunk_lines_with_overlap(file_path="one.txt", content=huge_line, max_tokens=20)
    assert len(long_res.chunks) >= 3
    assert all(c.token_count <= 20 for c in long_res.chunks)
    assert all(c.start_line == 1 and c.end_line == 1 for c in long_res.chunks)


def test_markdown_chunker_tracks_heading_hierarchy_and_ignores_code_fences() -> None:
    md = (
        "# Project\n"
        "Intro text.\n"
        "## Setup\n"
        "```bash\n"
        "# this comment inside code fence is not a heading\n"
        "echo hi\n"
        "```\n"
        "### Env\n"
        "Set `DATABASE_URL`.\n"
    )
    result = chunk_markdown(file_path="README.md", content=md, max_tokens=200)

    assert len(result.chunks) == 3
    assert [c.symbol_name for c in result.chunks] == ["Project", "Setup", "Env"]
    assert [c.qualified_symbol_name for c in result.chunks] == [
        "Project",
        "Project > Setup",
        "Project > Setup > Env",
    ]
    assert result.chunks[1].parent_symbol == "Project"
    assert result.chunks[2].parent_symbol == "Project > Setup"
    assert all(c.source_type == "doc" and c.chunking_method == "heading" for c in result.chunks)
    assert [c.chunk_index for c in result.chunks] == [0, 1, 2]


def test_naive_chunker_slices_fixed_windows_with_valid_line_numbers() -> None:
    content = "\n".join(f"def fn_{i}(): return {i}" for i in range(30))
    result = chunk_naive_fixed(
        file_path="app.py",
        content=content,
        max_tokens=30,
        overlap_chars=16,
        language="python",
    )

    assert len(result.chunks) >= 3
    assert all(c.chunking_method == "naive" for c in result.chunks)
    assert all(c.start_line >= 1 and c.start_line <= c.end_line for c in result.chunks)
    assert all(estimate_tokens(c.text) == c.token_count for c in result.chunks)


def test_registry_records_warning_and_falls_back_on_python_parse_error() -> None:
    def broken_python_chunker(**_kwargs: object) -> ChunkResult:
        raise ChunkParseError("Syntax error near line 1")

    res = chunk_file(
        file_path="broken.py",
        content="def bad(:\n    pass\n",
        strategy="ast",
        python_chunker=broken_python_chunker,
    )

    assert len(res.chunks) == 1
    assert res.chunks[0].chunking_method == "fallback"
    assert res.chunks[0].language == "python"
    assert len(res.warnings) == 1
    assert res.warnings[0].path == "broken.py"
    assert "Syntax error" in res.warnings[0].reason

    naive_res = chunk_file(file_path="README.md", content="# Hi\nBody\n", strategy="naive")
    assert naive_res.chunks[0].chunking_method == "naive"
    assert naive_res.chunks[0].source_type == "doc"

    with pytest.raises(ValueError):
        chunk_file(file_path="a.py", content="x=1", strategy="unknown")
