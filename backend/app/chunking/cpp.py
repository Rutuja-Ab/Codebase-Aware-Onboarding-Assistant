"""C++ AST-aware chunker using tree-sitter (FR-3.1-FR-3.5, FR-3.10-FR-3.14)."""

from collections.abc import Sequence

import tree_sitter
import tree_sitter_cpp

from app.chunking.base import (
    ChunkParseError,
    ChunkRecord,
    ChunkResult,
    ChunkWarning,
    estimate_tokens,
    make_chunk_record,
)
from app.chunking.fallback import chunk_lines_with_overlap

_CPP_LANGUAGE = tree_sitter.Language(tree_sitter_cpp.language())
_PARSER = tree_sitter.Parser(_CPP_LANGUAGE)
_AGGREGATE_SPECIFIERS = frozenset({"class_specifier", "struct_specifier"})
_PREPROC_CONTAINERS = frozenset({"preproc_ifdef", "preproc_if", "preproc_elif", "preproc_else"})
_STRUCTURAL_NODE_TYPES = frozenset(
    {
        "namespace_definition",
        "template_declaration",
        "function_definition",
        "class_specifier",
        "struct_specifier",
        "enum_specifier",
        "declaration",
        *_PREPROC_CONTAINERS,
    }
)


def _slice_text(source: bytes, start_byte: int, end_byte: int) -> str:
    return source[start_byte:end_byte].decode("utf-8")


def _context_header(file_path: str, parent_symbol: str | None = None) -> str:
    if parent_symbol:
        return f"// file: {file_path} | scope: {parent_symbol}\n"
    return f"// file: {file_path}\n"


def _strip_template_args(symbol: str) -> str:
    """Remove <...> template parameter/argument lists while preserving operator< / operator<<."""
    out: list[str] = []
    idx = 0
    length = len(symbol)
    while idx < length:
        ch = symbol[idx]
        if ch == "<":
            prefix = "".join(out[-8:])
            if prefix.endswith("operator"):
                # Keep comparison and shift operators intact (operator<, operator<<, operator<=>).
                while idx < length and symbol[idx] in "<>=":
                    out.append(symbol[idx])
                    idx += 1
                continue
            depth = 1
            idx += 1
            while idx < length and depth > 0:
                if symbol[idx] == "<":
                    depth += 1
                elif symbol[idx] == ">":
                    depth -= 1
                idx += 1
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _canonicalize_symbol(
    raw_name: str | None,
    scope_stack: Sequence[str],
) -> tuple[str | None, str | None, str | None, bool]:
    """Return (symbol_name, qualified_symbol_name, parent_symbol, is_qualified_declarator)."""
    if not raw_name:
        scope = "::".join(scope_stack) or None
        return None, None, scope, False

    cleaned = _strip_template_args(raw_name.strip())
    is_qualified_declarator = "::" in cleaned
    cleaned_no_leading = cleaned.lstrip(":")

    scope_parts = list(scope_stack)
    name_parts = [part.strip() for part in cleaned_no_leading.split("::") if part.strip()]
    if not name_parts:
        scope = "::".join(scope_parts) or None
        return None, None, scope, is_qualified_declarator

    if scope_parts and name_parts[: len(scope_parts)] == scope_parts:
        full_parts = name_parts
    else:
        full_parts = [*scope_parts, *name_parts]

    symbol_name = full_parts[-1]
    qualified_name = "::".join(full_parts)
    parent_symbol = "::".join(full_parts[:-1]) or None
    return symbol_name, qualified_name, parent_symbol, is_qualified_declarator


def _unwrap_template(node: tree_sitter.Node) -> tuple[tree_sitter.Node, tree_sitter.Node]:
    """Return (outer_template_or_node, inner_declaration)."""
    current = node
    while current.type == "template_declaration":
        inner = next(
            (
                child
                for child in current.children
                if child.type
                in {
                    "template_declaration",
                    "function_definition",
                    "declaration",
                    "field_declaration",
                    "class_specifier",
                    "struct_specifier",
                    "enum_specifier",
                    "alias_declaration",
                }
            ),
            None,
        )
        if inner is None:
            break
        current = inner
    return node, current


def _find_function_declarator(node: tree_sitter.Node) -> tree_sitter.Node | None:
    if node.type == "function_declarator":
        return node
    for child in node.children:
        found = _find_function_declarator(child)
        if found is not None:
            return found
    return None


def _declarator_name(func_declarator: tree_sitter.Node, source: bytes) -> str | None:
    declarator = func_declarator.child_by_field_name("declarator")
    if declarator is None:
        return None
    return _slice_text(source, declarator.start_byte, declarator.end_byte)


def _node_name(node: tree_sitter.Node, source: bytes) -> str | None:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return None
    return _slice_text(source, name_node.start_byte, name_node.end_byte)


def _namespace_segments(ns_node: tree_sitter.Node, source: bytes) -> list[str]:
    for child in ns_node.children:
        if child.type in {"namespace_identifier", "nested_namespace_specifier"}:
            raw = _slice_text(source, child.start_byte, child.end_byte).strip()
            parts = [part.strip() for part in raw.split("::") if part.strip()]
            if parts:
                return parts
    return ["(anonymous)"]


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
        language="cpp",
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


def _emit_fallback_region(
    chunks: list[ChunkRecord],
    warnings: list[ChunkWarning],
    *,
    file_path: str,
    snippet: str,
    start_line: int,
    end_line: int,
    max_tokens: int,
    scope_stack: Sequence[str],
) -> None:
    if not snippet.strip():
        return
    parent_symbol = "::".join(scope_stack) or None
    fallback_res = chunk_lines_with_overlap(
        file_path=file_path,
        content=snippet,
        max_tokens=max_tokens,
        overlap_lines=1,
        source_type="code",
        language="cpp",
        chunking_method="fallback",
        start_line_offset=start_line - 1,
        start_chunk_index=len(chunks),
        parent_symbol=parent_symbol,
    )
    chunks.extend(fallback_res.chunks)
    warnings.append(
        ChunkWarning(
            path=file_path,
            reason=f"Unparseable C++ macro or syntax region on lines {start_line}-{end_line}",
        )
    )


def _emit_function(
    chunks: list[ChunkRecord],
    *,
    source: bytes,
    file_path: str,
    outer_node: tree_sitter.Node,
    func_node: tree_sitter.Node,
    max_tokens: int,
    scope_stack: Sequence[str],
    inside_aggregate: bool,
    known_namespaces: set[str],
) -> None:
    func_decl = _find_function_declarator(func_node)
    raw_name = _declarator_name(func_decl, source) if func_decl is not None else None
    symbol_name, qualified_name, parent_symbol, is_qualified = _canonicalize_symbol(
        raw_name,
        scope_stack,
    )
    if inside_aggregate:
        symbol_kind = "method"
    elif is_qualified and parent_symbol not in known_namespaces:
        symbol_kind = "method"
    else:
        symbol_kind = "function"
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
                language="cpp",
                symbol_name=symbol_name,
                qualified_symbol_name=qualified_name,
                symbol_kind=symbol_kind,
                parent_symbol=parent_symbol,
            )
        )
        return

    body_node = func_node.child_by_field_name("body")
    statements = (
        [child for child in body_node.children if child.type not in {"{", "}"}]
        if body_node is not None
        else []
    )
    if body_node is None or not statements:
        _emit_line_split_ast(
            chunks,
            file_path=file_path,
            snippet=snippet,
            start_line=outer_node.start_point.row + 1,
            max_tokens=max_tokens,
            header=header,
            symbol_name=symbol_name,
            qualified_symbol_name=qualified_name,
            symbol_kind=symbol_kind,
            parent_symbol=parent_symbol,
        )
        return

    sig_prefix = _slice_text(source, outer_node.start_byte, body_node.start_byte).rstrip()
    first_part = True
    stmt_idx = 0

    while stmt_idx < len(statements):
        part_header = (
            f"{header}{sig_prefix}\n"
            if first_part
            else f"{header}// continuation of {qualified_name or symbol_name or 'function'}\n"
        )
        first_part = False

        start_stmt = statements[stmt_idx]
        end_stmt = start_stmt
        probe_idx = stmt_idx + 1
        while probe_idx < len(statements):
            candidate_stmt = statements[probe_idx]
            candidate_body = _slice_text(source, start_stmt.start_byte, candidate_stmt.end_byte)
            if estimate_tokens(f"{part_header}{candidate_body}") > max_tokens:
                break
            end_stmt = candidate_stmt
            probe_idx += 1

        part_body = _slice_text(source, start_stmt.start_byte, end_stmt.end_byte)
        part_text = f"{part_header}{part_body}"
        if estimate_tokens(part_text) <= max_tokens:
            part_start_line = (
                outer_node.start_point.row + 1
                if start_stmt == statements[0]
                else start_stmt.start_point.row + 1
            )
            chunks.append(
                make_chunk_record(
                    source_type="code",
                    chunk_index=len(chunks),
                    chunking_method="ast",
                    text=part_text,
                    file_path=file_path,
                    start_line=part_start_line,
                    end_line=end_stmt.end_point.row + 1,
                    language="cpp",
                    symbol_name=symbol_name,
                    qualified_symbol_name=qualified_name,
                    symbol_kind=symbol_kind,
                    parent_symbol=parent_symbol,
                )
            )
        else:
            _emit_line_split_ast(
                chunks,
                file_path=file_path,
                snippet=part_body,
                start_line=start_stmt.start_point.row + 1,
                max_tokens=max_tokens,
                header=part_header,
                symbol_name=symbol_name,
                qualified_symbol_name=qualified_name,
                symbol_kind=symbol_kind,
                parent_symbol=parent_symbol,
            )

        stmt_idx = probe_idx


def _emit_function_declaration(
    chunks: list[ChunkRecord],
    *,
    source: bytes,
    file_path: str,
    outer_node: tree_sitter.Node,
    func_decl: tree_sitter.Node,
    max_tokens: int,
    scope_stack: Sequence[str],
) -> None:
    raw_name = _declarator_name(func_decl, source)
    symbol_name, qualified_name, parent_symbol, _ = _canonicalize_symbol(raw_name, scope_stack)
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
                language="cpp",
                symbol_name=symbol_name,
                qualified_symbol_name=qualified_name,
                symbol_kind="declaration",
                parent_symbol=parent_symbol,
            )
        )
    else:
        _emit_line_split_ast(
            chunks,
            file_path=file_path,
            snippet=snippet,
            start_line=outer_node.start_point.row + 1,
            max_tokens=max_tokens,
            header=header,
            symbol_name=symbol_name,
            qualified_symbol_name=qualified_name,
            symbol_kind="declaration",
            parent_symbol=parent_symbol,
        )


def _emit_enum(
    chunks: list[ChunkRecord],
    *,
    source: bytes,
    file_path: str,
    outer_node: tree_sitter.Node,
    enum_node: tree_sitter.Node,
    max_tokens: int,
    scope_stack: Sequence[str],
) -> None:
    raw_name = _node_name(enum_node, source)
    symbol_name, qualified_name, parent_symbol, _ = _canonicalize_symbol(raw_name, scope_stack)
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
                language="cpp",
                symbol_name=symbol_name,
                qualified_symbol_name=qualified_name,
                symbol_kind="enum",
                parent_symbol=parent_symbol,
            )
        )
    else:
        _emit_line_split_ast(
            chunks,
            file_path=file_path,
            snippet=snippet,
            start_line=outer_node.start_point.row + 1,
            max_tokens=max_tokens,
            header=header,
            symbol_name=symbol_name,
            qualified_symbol_name=qualified_name,
            symbol_kind="enum",
            parent_symbol=parent_symbol,
        )


def _emit_aggregate(
    chunks: list[ChunkRecord],
    warnings: list[ChunkWarning],
    *,
    source: bytes,
    file_path: str,
    outer_node: tree_sitter.Node,
    agg_node: tree_sitter.Node,
    max_tokens: int,
    scope_stack: Sequence[str],
    known_namespaces: set[str],
) -> None:
    raw_name = _node_name(agg_node, source)
    symbol_name, qualified_name, parent_symbol, _ = _canonicalize_symbol(raw_name, scope_stack)
    symbol_kind = "struct" if agg_node.type == "struct_specifier" else "class"
    header = _context_header(file_path, parent_symbol)
    snippet = _slice_text(source, outer_node.start_byte, outer_node.end_byte)
    full_text = f"{header}{snippet}"

    body_node = agg_node.child_by_field_name("body")
    if body_node is None or (not outer_node.has_error and estimate_tokens(full_text) <= max_tokens):
        chunks.append(
            make_chunk_record(
                source_type="code",
                chunk_index=len(chunks),
                chunking_method="ast",
                text=full_text,
                file_path=file_path,
                start_line=outer_node.start_point.row + 1,
                end_line=outer_node.end_point.row + 1,
                language="cpp",
                symbol_name=symbol_name,
                qualified_symbol_name=qualified_name,
                symbol_kind=symbol_kind,
                parent_symbol=parent_symbol,
            )
        )
        return

    inner_scope = [*scope_stack, symbol_name] if symbol_name else list(scope_stack)
    agg_sig = _slice_text(source, outer_node.start_byte, body_node.start_byte).rstrip()
    field_buffer: list[tree_sitter.Node] = []

    def _flush_fields() -> None:
        if not field_buffer:
            return
        body_snippet = _slice_text(source, field_buffer[0].start_byte, field_buffer[-1].end_byte)
        part_snippet = f"{agg_sig} {{\n{body_snippet}\n}}"
        part_text = f"{header}{part_snippet}"
        if estimate_tokens(part_text) <= max_tokens:
            chunks.append(
                make_chunk_record(
                    source_type="code",
                    chunk_index=len(chunks),
                    chunking_method="ast",
                    text=part_text,
                    file_path=file_path,
                    start_line=outer_node.start_point.row + 1,
                    end_line=field_buffer[-1].end_point.row + 1,
                    language="cpp",
                    symbol_name=symbol_name,
                    qualified_symbol_name=qualified_name,
                    symbol_kind=symbol_kind,
                    parent_symbol=parent_symbol,
                )
            )
        else:
            _emit_line_split_ast(
                chunks,
                file_path=file_path,
                snippet=part_snippet,
                start_line=outer_node.start_point.row + 1,
                max_tokens=max_tokens,
                header=header,
                symbol_name=symbol_name,
                qualified_symbol_name=qualified_name,
                symbol_kind=symbol_kind,
                parent_symbol=parent_symbol,
            )
        field_buffer.clear()

    for member in body_node.children:
        if member.type in {"{", "}", ";", ":"}:
            continue
        if member.type == "ERROR":
            _flush_fields()
            _emit_fallback_region(
                chunks,
                warnings,
                file_path=file_path,
                snippet=_slice_text(source, member.start_byte, member.end_byte),
                start_line=member.start_point.row + 1,
                end_line=member.end_point.row + 1,
                max_tokens=max_tokens,
                scope_stack=inner_scope,
            )
            continue

        member_outer, member_inner = _unwrap_template(member)
        if member_inner.type == "function_definition" and not member_outer.has_error:
            _flush_fields()
            _emit_function(
                chunks,
                source=source,
                file_path=file_path,
                outer_node=member_outer,
                func_node=member_inner,
                max_tokens=max_tokens,
                scope_stack=inner_scope,
                inside_aggregate=True,
                known_namespaces=known_namespaces,
            )
        elif (
            member_inner.type in _AGGREGATE_SPECIFIERS
            and member_inner.child_by_field_name("body")
        ):
            _flush_fields()
            _emit_aggregate(
                chunks,
                warnings,
                source=source,
                file_path=file_path,
                outer_node=member_outer,
                agg_node=member_inner,
                max_tokens=max_tokens,
                scope_stack=inner_scope,
                known_namespaces=known_namespaces,
            )
        elif (
            member_inner.type == "enum_specifier"
            and member_inner.child_by_field_name("body")
            and not member_outer.has_error
        ):
            _flush_fields()
            _emit_enum(
                chunks,
                source=source,
                file_path=file_path,
                outer_node=member_outer,
                enum_node=member_inner,
                max_tokens=max_tokens,
                scope_stack=inner_scope,
            )
        elif (
            member_inner.type in {"declaration", "field_declaration"}
            and not member_outer.has_error
        ):
            func_decl = _find_function_declarator(member_inner)
            if func_decl is not None:
                _flush_fields()
                _emit_function_declaration(
                    chunks,
                    source=source,
                    file_path=file_path,
                    outer_node=member_outer,
                    func_decl=func_decl,
                    max_tokens=max_tokens,
                    scope_stack=inner_scope,
                )
            else:
                field_buffer.append(member)
        elif member_outer.has_error:
            _flush_fields()
            _emit_fallback_region(
                chunks,
                warnings,
                file_path=file_path,
                snippet=_slice_text(source, member.start_byte, member.end_byte),
                start_line=member.start_point.row + 1,
                end_line=member.end_point.row + 1,
                max_tokens=max_tokens,
                scope_stack=inner_scope,
            )
        else:
            field_buffer.append(member)

    _flush_fields()


def _flush_module_buffer(
    chunks: list[ChunkRecord],
    buffer: list[tree_sitter.Node],
    *,
    source: bytes,
    file_path: str,
    max_tokens: int,
    scope_stack: Sequence[str],
) -> None:
    if not buffer:
        return
    parent_symbol = "::".join(scope_stack) or None
    header = _context_header(file_path, parent_symbol)
    snippet = _slice_text(source, buffer[0].start_byte, buffer[-1].end_byte)
    full_text = f"{header}{snippet}"
    start_line = buffer[0].start_point.row + 1
    end_line = buffer[-1].end_point.row + 1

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
                language="cpp",
                symbol_kind="module",
                parent_symbol=parent_symbol,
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
            symbol_kind="module",
            parent_symbol=parent_symbol,
        )
    buffer.clear()


def _preproc_has_structural_children(node: tree_sitter.Node) -> bool:
    for child in node.children:
        if child.type in _STRUCTURAL_NODE_TYPES:
            return True
    return False


def _walk_declarations(
    nodes: Sequence[tree_sitter.Node],
    *,
    chunks: list[ChunkRecord],
    warnings: list[ChunkWarning],
    source: bytes,
    file_path: str,
    max_tokens: int,
    scope_stack: list[str],
    known_namespaces: set[str],
) -> None:
    module_buffer: list[tree_sitter.Node] = []
    error_buffer: list[tree_sitter.Node] = []

    def _flush_errors() -> None:
        if not error_buffer:
            return
        snippet = _slice_text(source, error_buffer[0].start_byte, error_buffer[-1].end_byte)
        _emit_fallback_region(
            chunks,
            warnings,
            file_path=file_path,
            snippet=snippet,
            start_line=error_buffer[0].start_point.row + 1,
            end_line=error_buffer[-1].end_point.row + 1,
            max_tokens=max_tokens,
            scope_stack=scope_stack,
        )
        error_buffer.clear()

    def _flush_non_ast() -> None:
        _flush_module_buffer(
            chunks,
            module_buffer,
            source=source,
            file_path=file_path,
            max_tokens=max_tokens,
            scope_stack=scope_stack,
        )
        _flush_errors()

    for node in nodes:
        if node.type in {"{", "}", ";"}:
            continue

        if node.type == "namespace_definition":
            _flush_non_ast()
            body_node = node.child_by_field_name("body")
            if body_node is not None:
                ns_parts = _namespace_segments(node, source)
                next_scope = [*scope_stack, *ns_parts]
                known_namespaces.add("::".join(next_scope))
                _walk_declarations(
                    body_node.children,
                    chunks=chunks,
                    warnings=warnings,
                    source=source,
                    file_path=file_path,
                    max_tokens=max_tokens,
                    scope_stack=next_scope,
                    known_namespaces=known_namespaces,
                )
            continue

        if node.type in _PREPROC_CONTAINERS and _preproc_has_structural_children(node):
            _flush_non_ast()
            _walk_declarations(
                node.children,
                chunks=chunks,
                warnings=warnings,
                source=source,
                file_path=file_path,
                max_tokens=max_tokens,
                scope_stack=scope_stack,
                known_namespaces=known_namespaces,
            )
            continue

        if node.type == "ERROR":
            _flush_module_buffer(
                chunks,
                module_buffer,
                source=source,
                file_path=file_path,
                max_tokens=max_tokens,
                scope_stack=scope_stack,
            )
            error_buffer.append(node)
            continue

        outer_node, inner_node = _unwrap_template(node)
        if inner_node.type == "function_definition" and not outer_node.has_error:
            _flush_non_ast()
            _emit_function(
                chunks,
                source=source,
                file_path=file_path,
                outer_node=outer_node,
                func_node=inner_node,
                max_tokens=max_tokens,
                scope_stack=scope_stack,
                inside_aggregate=False,
                known_namespaces=known_namespaces,
            )
            continue

        if inner_node.type in _AGGREGATE_SPECIFIERS and inner_node.child_by_field_name("body"):
            _flush_non_ast()
            _emit_aggregate(
                chunks,
                warnings,
                source=source,
                file_path=file_path,
                outer_node=outer_node,
                agg_node=inner_node,
                max_tokens=max_tokens,
                scope_stack=scope_stack,
                known_namespaces=known_namespaces,
            )
            continue

        if (
            inner_node.type == "enum_specifier"
            and inner_node.child_by_field_name("body")
            and not outer_node.has_error
        ):
            _flush_non_ast()
            _emit_enum(
                chunks,
                source=source,
                file_path=file_path,
                outer_node=outer_node,
                enum_node=inner_node,
                max_tokens=max_tokens,
                scope_stack=scope_stack,
            )
            continue

        if inner_node.type == "declaration" and not outer_node.has_error:
            func_decl = _find_function_declarator(inner_node)
            if func_decl is not None:
                _flush_non_ast()
                _emit_function_declaration(
                    chunks,
                    source=source,
                    file_path=file_path,
                    outer_node=outer_node,
                    func_decl=func_decl,
                    max_tokens=max_tokens,
                    scope_stack=scope_stack,
                )
                continue

        if outer_node.has_error:
            _flush_module_buffer(
                chunks,
                module_buffer,
                source=source,
                file_path=file_path,
                max_tokens=max_tokens,
                scope_stack=scope_stack,
            )
            error_buffer.append(node)
            continue

        _flush_errors()
        if module_buffer:
            candidate = _slice_text(source, module_buffer[0].start_byte, node.end_byte)
            header = _context_header(file_path, "::".join(scope_stack) or None)
            if estimate_tokens(f"{header}{candidate}") > max_tokens:
                _flush_module_buffer(
                    chunks,
                    module_buffer,
                    source=source,
                    file_path=file_path,
                    max_tokens=max_tokens,
                    scope_stack=scope_stack,
                )
        module_buffer.append(node)

    _flush_non_ast()


def chunk_cpp(
    *,
    file_path: str,
    content: str,
    max_tokens: int = 512,
) -> ChunkResult:
    """Parse C++ source with tree-sitter and emit AST-aware chunks (FR-3.10-FR-3.14).

    Namespaces and templates are carried as parent_symbol / qualified_symbol_name context
    rather than standalone chunks. Unparseable macro or syntax regions fall back cleanly
    to line-aware chunking with recorded warnings; if no AST symbols are parsed and errors
    exist, ChunkParseError triggers full-file fallback in registry.py.
    """
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if not content.strip():
        return ChunkResult()

    source = content.encode("utf-8")
    tree = _PARSER.parse(source)

    chunks: list[ChunkRecord] = []
    warnings: list[ChunkWarning] = []
    _walk_declarations(
        tree.root_node.children,
        chunks=chunks,
        warnings=warnings,
        source=source,
        file_path=file_path,
        max_tokens=max_tokens,
        scope_stack=[],
        known_namespaces=set(),
    )

    has_ast_symbol = any(chunk.chunking_method == "ast" and chunk.symbol_name for chunk in chunks)
    if tree.root_node.has_error and not has_ast_symbol:
        raise ChunkParseError("C++ syntax error or unparseable macro region")

    return ChunkResult(chunks=chunks, warnings=warnings)
