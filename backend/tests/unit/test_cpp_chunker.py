"""Unit and golden tests for C++ AST chunking, templates, namespaces, fallback, and extensions."""

from app.chunking.base import ChunkParseError
from app.chunking.cpp import chunk_cpp
from app.chunking.registry import chunk_file, infer_language


def test_cpp_chunker_namespaces_templates_classes_structs_enums_and_out_of_line_methods() -> None:
    header = """#include <string>

namespace app::auth {

enum class Mode {
    Fast,
    Safe,
};

struct Policy {
    int max_age;
};

template <typename T>
class Box {
public:
    ~Box();
    bool operator==(const Box& other) const;
};

int hash_token(const std::string& raw);

}

template <typename T>
app::auth::Box<T>::~Box() {}

template <typename T>
bool app::auth::Box<T>::operator==(const Box& other) const {
    return true;
}

int app::auth::hash_token(const std::string& raw) {
    return static_cast<int>(raw.size());
}
"""
    res = chunk_cpp(file_path="include/auth.hpp", content=header, max_tokens=512)
    assert res.warnings == []
    assert all(c.chunking_method == "ast" for c in res.chunks)
    assert all(c.language == "cpp" for c in res.chunks)

    # Namespaces & templates do NOT become standalone chunks; they carry parent/qualified context.
    assert not any(c.symbol_kind == "namespace" for c in res.chunks)
    by_qname = {c.qualified_symbol_name: c for c in res.chunks if c.qualified_symbol_name}

    assert by_qname["app::auth::Mode"].symbol_kind == "enum"
    assert by_qname["app::auth::Mode"].parent_symbol == "app::auth"

    assert by_qname["app::auth::Policy"].symbol_kind == "struct"
    assert by_qname["app::auth::Policy"].parent_symbol == "app::auth"

    assert by_qname["app::auth::Box"].symbol_kind == "class"
    assert by_qname["app::auth::Box"].parent_symbol == "app::auth"
    assert "template <typename T>" in by_qname["app::auth::Box"].text

    # Out-of-line template methods strip <T> and preserve operator== / ~Box cleanly.
    assert by_qname["app::auth::Box::~Box"].symbol_kind == "method"
    assert by_qname["app::auth::Box::~Box"].parent_symbol == "app::auth::Box"
    assert by_qname["app::auth::Box::operator=="].symbol_kind == "method"
    assert by_qname["app::auth::Box::operator=="].parent_symbol == "app::auth::Box"

    # Free function declaration and out-of-line definition share canonical qualified_symbol_name.
    hash_chunks = [c for c in res.chunks if c.qualified_symbol_name == "app::auth::hash_token"]
    assert len(hash_chunks) == 2
    assert {c.symbol_kind for c in hash_chunks} == {"declaration", "function"}


def test_cpp_chunker_splits_oversized_class_and_function_cleanly() -> None:
    large_class = """namespace core {
class Engine {
public:
    Engine() {}
    void start(int workers);
    void stop();
    int compute_score(int x) {
        int a = x + 1;
        int b = a * 2;
        int c = b + 3;
        int d = c + 4;
        return d;
    }
};
}
"""
    res = chunk_cpp(file_path="include/engine.hpp", content=large_class, max_tokens=28)
    assert res.warnings == []
    assert any(
        c.qualified_symbol_name == "core::Engine::start" and c.symbol_kind == "declaration"
        for c in res.chunks
    )
    assert any(
        c.qualified_symbol_name == "core::Engine::stop" and c.symbol_kind == "declaration"
        for c in res.chunks
    )
    assert any(
        c.qualified_symbol_name == "core::Engine::compute_score" and c.symbol_kind == "method"
        for c in res.chunks
    )


def test_cpp_macro_region_fallback_preserves_valid_ast_chunks_with_warning() -> None:
    mixed_source = """namespace app {
MY_CUSTOM_MACRO(a, b, { unparsed @@ tokens })

int valid_helper(int value) {
    return value * 2;
}
}
"""
    res = chunk_file(
        file_path="src/mixed.cpp", content=mixed_source, strategy="ast", max_tokens=512
    )
    assert len(res.warnings) >= 1
    assert any("src/mixed.cpp" == w.path for w in res.warnings)
    assert any(c.chunking_method == "fallback" for c in res.chunks)
    assert any(
        c.chunking_method == "ast" and c.qualified_symbol_name == "app::valid_helper"
        for c in res.chunks
    )


def test_cpp_full_syntax_error_falls_back_via_registry_with_warning() -> None:
    broken = "int broken_fn( {{{ ;;;"
    try:
        chunk_cpp(file_path="src/broken.cpp", content=broken, max_tokens=512)
        raised = False
    except ChunkParseError:
        raised = True
    assert raised is True

    res = chunk_file(file_path="src/broken.cpp", content=broken, strategy="ast", max_tokens=512)
    assert len(res.warnings) == 1
    assert res.warnings[0].path == "src/broken.cpp"
    assert len(res.chunks) >= 1
    assert all(c.chunking_method == "fallback" and c.language == "cpp" for c in res.chunks)


def test_configurable_cpp_extensions() -> None:
    sample = "int custom_ext_fn(int n) { return n + 1; }\n"
    assert infer_language("include/detail.inl") is None
    assert infer_language("include/detail.inl", cpp_extensions=[".inl", ".ipp"]) == "cpp"

    default_res = chunk_file(file_path="include/detail.inl", content=sample, strategy="ast")
    assert default_res.chunks[0].chunking_method == "fallback"

    custom_res = chunk_file(
        file_path="include/detail.inl",
        content=sample,
        strategy="ast",
        cpp_extensions=[".inl"],
    )
    assert custom_res.chunks[0].chunking_method == "ast"
    assert custom_res.chunks[0].language == "cpp"
    assert custom_res.chunks[0].qualified_symbol_name == "custom_ext_fn"
