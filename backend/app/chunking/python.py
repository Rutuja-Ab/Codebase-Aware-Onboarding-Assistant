"""Python AST-aware chunker using tree-sitter (FR-3.1-FR-3.5, FR-3.9)."""

import tree_sitter
import tree_sitter_python

from app.chunking.base import (
    ChunkParseError,
    ChunkRecord,
    ChunkResult,
    estimate_tokens,
    make_chunk_record,
)
from app.chunking.fallback import chunk_lines_with_overlap

_PY_LANGUAGE = tree_sitter.Language(tree_sitter_python.language())
_PARSER = tree_sitter.Parser(_PY_LANGUAGE)
_FUNCTION_LIKE_TYPES = frozenset({"function_definition", "class_definition"})


def _unwrap_definition(node: tree_sitter.Node) -> tuple[tree_sitter.Node, tree_sitter.Node]:
    """Return (outer_node_with_decorators, inner_definition_node)."""
    if node.type == "decorated_definition":
        inner = node.child_by_field_name("definition")
        if inner is not None:
            return node, inner
    return node, node


def _node_name(node: tree_sitter.Node) -> str | None:
    name_node = node.child_by_field_name("name")
    if name_node is None or name_node.text is None:
        return None
    return name_node.text.decode("utf-8")


def _context_header(file_path: str, parent_symbol: str | None = None) -> str:
    if parent_symbol:
        return f"# file: {file_path} | scope: {parent_symbol}\n"
    return f"# file: {file_path}\n"


def _slice_text(source: bytes, start_byte: int, end_byte: int) -> str:
    return source[start_byte:end_byte].decode("utf-8")


def _emit_line_split_ast(
    chunks: list[ChunkRecord],
    *,
    file_path: str,
    snippet: str,
    start_line: int,
    max_tokens: int,
    header: str,
    symbol_name: str | None,
    qualified_symbol_name: str | None,
    symbol_kind: str | None,
    parent_symbol: str | None,
) -> None:
    split_res = chunk_lines_with_overlap(
        file_path=file_path,
        content=snippet,
        max_tokens=max_tokens,
        overlap_lines=1,
        source_type="code",
        language="python",
        chunking_method="ast",
        start_line_offset=start_line - 1,
        start_chunk_index=len(chunks),
        header_override=header,
        symbol_name=symbol_name,
        qualified_symbol_name=qualified_symbol_name,
        symbol_kind=symbol_kind,
        parent_symbol=parent_symbol,
    )
    chunks.extend(split_res.chunks)


def _emit_function(
    chunks: list[ChunkRecord],
    *,
    source: bytes,
    file_path: str,
    outer_node: tree_sitter.Node,
    func_node: tree_sitter.Node,
    max_tokens: int,
    parent_symbol: str | None,
) -> None:
    func_name = _node_name(func_node)
    symbol_kind = "method" if parent_symbol else "function"
    qualified_name = f"{parent_symbol}.{func_name}" if parent_symbol and func_name else func_name
    header = _context_header(file_path, parent_symbol)
    snippet = _slice_text(source, outer_node.start_byte, outer_node.end_byte)
    full_text = f"{header}{snippet}"

    if estimate_tokens(full_text) <= max_tokens:
        chunks.append(
            make_chunk_record(
                source_type="code",
                chunk_index=len(chunks),
                chunking_method="ast",
                text=full_text,
                file_path=file_path,
                start_line=outer_node.start_point.row + 1,
                end_line=outer_node.end_point.row + 1,
                language="python",
                symbol_name=func_name,
                qualified_symbol_name=qualified_name,
                symbol_kind=symbol_kind,
                parent_symbol=parent_symbol,
            )
        )
        return

    body_node = func_node.child_by_field_name("body")
    statements = [child for child in body_node.children] if body_node is not None else []
    if not statements:
        _emit_line_split_ast(
            chunks,
            file_path=file_path,
            snippet=snippet,
            start_line=outer_node.start_point.row + 1,
            max_tokens=max_tokens,
            header=header,
            symbol_name=func_name,
            qualified_symbol_name=qualified_name,
            symbol_kind=symbol_kind,
            parent_symbol=parent_symbol,
        )
        return

    # Keep decorator + def signature on the first split part; split inner body at statements.
    sig_prefix = _slice_text(source, outer_node.start_byte, body_node.start_byte).rstrip()
    first_part = True
    group_start_idx = 0

    while group_start_idx < len(statements):
        part_header = (
            f"{header}{sig_prefix}\n"
            if first_part
            else _context_header(file_path, qualified_name or parent_symbol)
        )
        group_end_idx = group_start_idx
        while group_end_idx < len(statements):
            candidate_slice = _slice_text(
                source,
                statements[group_start_idx].start_byte,
                statements[group_end_idx].end_byte,
            )
            if (
                group_end_idx > group_start_idx
                and estimate_tokens(f"{part_header}{candidate_slice}") > max_tokens
            ):
                break
            group_end_idx += 1

        group_nodes = statements[group_start_idx:group_end_idx]
        group_text = _slice_text(
            source,
            group_nodes[0].start_byte,
            group_nodes[-1].end_byte,
        )
        part_text = f"{part_header}{group_text}"
        start_line = (
            outer_node.start_point.row + 1 if first_part else group_nodes[0].start_point.row + 1
        )
        end_line = group_nodes[-1].end_point.row + 1

        if estimate_tokens(part_text) <= max_tokens:
            chunks.append(
                make_chunk_record(
                    source_type="code",
                    chunk_index=len(chunks),
                    chunking_method="ast",
                    text=part_text,
                    file_path=file_path,
                    start_line=start_line,
                    end_line=end_line,
                    language="python",
                    symbol_name=func_name,
                    qualified_symbol_name=qualified_name,
                    symbol_kind=symbol_kind,
                    parent_symbol=qualified_name if not first_part else parent_symbol,
                )
            )
        else:
            _emit_line_split_ast(
                chunks,
                file_path=file_path,
                snippet=group_text,
                start_line=group_nodes[0].start_point.row + 1,
                max_tokens=max_tokens,
                header=part_header,
                symbol_name=func_name,
                qualified_symbol_name=qualified_name,
                symbol_kind=symbol_kind,
                parent_symbol=qualified_name if not first_part else parent_symbol,
            )

        first_part = False
        group_start_idx = group_end_idx


def _emit_class(
    chunks: list[ChunkRecord],
    *,
    source: bytes,
    file_path: str,
    outer_node: tree_sitter.Node,
    class_node: tree_sitter.Node,
    max_tokens: int,
) -> None:
    class_name = _node_name(class_node)
    header = _context_header(file_path)
    snippet = _slice_text(source, outer_node.start_byte, outer_node.end_byte)
    full_text = f"{header}{snippet}"

    if estimate_tokens(full_text) <= max_tokens:
        chunks.append(
            make_chunk_record(
                source_type="code",
                chunk_index=len(chunks),
                chunking_method="ast",
                text=full_text,
                file_path=file_path,
                start_line=outer_node.start_point.row + 1,
                end_line=outer_node.end_point.row + 1,
                language="python",
                symbol_name=class_name,
                qualified_symbol_name=class_name,
                symbol_kind="class",
                parent_symbol=None,
            )
        )
        return

    body_node = class_node.child_by_field_name("body")
    if body_node is None:
        return

    class_sig = _slice_text(source, outer_node.start_byte, body_node.start_byte).rstrip()
    class_preamble_nodes: list[tree_sitter.Node] = []

    def _flush_preamble() -> None:
        if not class_preamble_nodes:
            return
        body_snippet = _slice_text(
            source,
            class_preamble_nodes[0].start_byte,
            class_preamble_nodes[-1].end_byte,
        )
        preamble_text = f"{header}{class_sig}\n    {body_snippet}"
        if estimate_tokens(preamble_text) <= max_tokens:
            chunks.append(
                make_chunk_record(
                    source_type="code",
                    chunk_index=len(chunks),
                    chunking_method="ast",
                    text=preamble_text,
                    file_path=file_path,
                    start_line=outer_node.start_point.row + 1,
                    end_line=class_preamble_nodes[-1].end_point.row + 1,
                    language="python",
                    symbol_name=class_name,
                    qualified_symbol_name=class_name,
                    symbol_kind="class",
                    parent_symbol=None,
                )
            )
        else:
            _emit_line_split_ast(
                chunks,
                file_path=file_path,
                snippet=f"{class_sig}\n{body_snippet}",
                start_line=outer_node.start_point.row + 1,
                max_tokens=max_tokens,
                header=header,
                symbol_name=class_name,
                qualified_symbol_name=class_name,
                symbol_kind="class",
                parent_symbol=None,
            )
        class_preamble_nodes.clear()

    for member in body_node.children:
        member_outer, member_inner = _unwrap_definition(member)
        if member_inner.type == "function_definition":
            _flush_preamble()
            _emit_function(
                chunks,
                source=source,
                file_path=file_path,
                outer_node=member_outer,
                func_node=member_inner,
                max_tokens=max_tokens,
                parent_symbol=class_name,
            )
        elif member.type not in {"pass_statement", "newline"}:
            class_preamble_nodes.append(member)

    _flush_preamble()


def _flush_module_buffer(
    chunks: list[ChunkRecord],
    buffer: list[tree_sitter.Node],
    *,
    source: bytes,
    file_path: str,
    max_tokens: int,
) -> None:
    if not buffer:
        return
    header = _context_header(file_path)
    snippet = _slice_text(source, buffer[0].start_byte, buffer[-1].end_byte)
    full_text = f"{header}{snippet}"
    start_line = buffer[0].start_point.row + 1
    end_line = buffer[-1].end_point.row + 1
    symbol_kind = "module"

    if estimate_tokens(full_text) <= max_tokens:
        chunks.append(
            make_chunk_record(
                source_type="code",
                chunk_index=len(chunks),
                chunking_method="ast",
                text=full_text,
                file_path=file_path,
                start_line=start_line,
                end_line=end_line,
                language="python",
                symbol_kind=symbol_kind,
            )
        )
    else:
        _emit_line_split_ast(
            chunks,
            file_path=file_path,
            snippet=snippet,
            start_line=start_line,
            max_tokens=max_tokens,
            header=header,
            symbol_name=None,
            qualified_symbol_name=None,
            symbol_kind=symbol_kind,
            parent_symbol=None,
        )
    buffer.clear()


def chunk_python(
    *,
    file_path: str,
    content: str,
    max_tokens: int = 512,
) -> ChunkResult:
    """Parse Python source with tree-sitter and emit AST-aware chunks (FR-3.1-FR-3.5, FR-3.9).

    Raises ChunkParseError when tree-sitter detects syntax errors so registry.py
    falls back to the line-aware chunker and records a warning.
    """
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if not content.strip():
        return ChunkResult()

    source = content.encode("utf-8")
    tree = _PARSER.parse(source)
    if tree.root_node.has_error:
        raise ChunkParseError("Python syntax error")

    chunks: list[ChunkRecord] = []
    module_buffer: list[tree_sitter.Node] = []
    header = _context_header(file_path)

    for node in tree.root_node.children:
        outer_node, inner_node = _unwrap_definition(node)
        if inner_node.type in _FUNCTION_LIKE_TYPES:
            _flush_module_buffer(
                chunks, module_buffer, source=source, file_path=file_path, max_tokens=max_tokens
            )
            if inner_node.type == "function_definition":
                _emit_function(
                    chunks,
                    source=source,
                    file_path=file_path,
                    outer_node=outer_node,
                    func_node=inner_node,
                    max_tokens=max_tokens,
                    parent_symbol=None,
                )
            else:
                _emit_class(
                    chunks,
                    source=source,
                    file_path=file_path,
                    outer_node=outer_node,
                    class_node=inner_node,
                    max_tokens=max_tokens,
                )
            continue

        # Merge small adjacent module-level statements within max_tokens (FR-3.4, FR-3.9).
        if module_buffer:
            merged_snippet = _slice_text(source, module_buffer[0].start_byte, node.end_byte)
            if estimate_tokens(f"{header}{merged_snippet}") > max_tokens:
                _flush_module_buffer(
                    chunks, module_buffer, source=source, file_path=file_path, max_tokens=max_tokens
                )
        module_buffer.append(node)

    _flush_module_buffer(
        chunks, module_buffer, source=source, file_path=file_path, max_tokens=max_tokens
    )
    return ChunkResult(chunks=chunks)
