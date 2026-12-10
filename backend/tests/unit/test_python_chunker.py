
"""Golden tests for the Python AST chunker."""

from app.chunking.python import chunk_python
from app.chunking.registry import chunk_file


def test_python_chunker_decorated_function_and_class() -> None:
    code = '@dec\ndef greet():\n    """Hi."""\n    return "hi"\n'

    res = chunk_python(
        file_path="app.py",
        content=code,
        max_tokens=200,
    )

    assert len(res.chunks) == 1

    chunk = res.chunks[0]

    assert chunk.symbol_name == "greet"
    assert chunk.symbol_kind == "function"
    assert chunk.start_line == 1
    assert chunk.end_line == 4
    assert "# file: app.py\n" + "@dec" in chunk.text


def test_python_chunker_splits_oversized_class_into_methods() -> None:
    code = (
        "class Service:\n"
        "    def m1(self):\n"
        "        return 1\n\n"
        "    def m2(self):\n"
        "        return 2\n"
    )

    res = chunk_python(
        file_path="svc.py",
        content=code,
        max_tokens=20,
    )

    assert len(res.chunks) == 2

    for chunk in res.chunks:
        assert chunk.symbol_kind == "method"
        assert chunk.parent_symbol == "Service"
        assert chunk.qualified_symbol_name in {
            "Service.m1",
            "Service.m2",
        }
        assert "# file: svc.py | scope: Service\n" in chunk.text


def test_python_chunker_merges_small_adjacent_module_units() -> None:
    code = "import os\nimport sys\nTIMEOUT = 30\n"

    res = chunk_python(
        file_path="cfg.py",
        content=code,
        max_tokens=200,
    )

    assert len(res.chunks) == 1

    chunk = res.chunks[0]

    assert chunk.symbol_kind == "module"
    assert "import os" in chunk.text
    assert "import sys" in chunk.text
    assert "TIMEOUT = 30" in chunk.text


def test_python_syntax_error_falls_back_with_warning() -> None:
    res = chunk_file(
        file_path="bad.py",
        content="def broken(:\n    pass\n",
    )

    assert len(res.warnings) == 1
    assert len(res.chunks) >= 1
    assert res.chunks[0].chunking_method == "fallback"
