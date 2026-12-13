import { useEffect, useId, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchFileChunks, listRepoFiles, type FileSummary } from "../api/client";
import { CodeBlock } from "../components/CodeBlock";
import { SearchIcon } from "../components/Icons";
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  StatusBadge,
} from "../components/States";
import { useResolvedRepo } from "../hooks/useResolvedRepo";
import { formatCount, middleTruncatePath } from "../lib/format";
import { ErrorPage } from "./ErrorPage";

export function InspectorPage({ isSample = false }: { isSample?: boolean }) {
  const resolved = useResolvedRepo(isSample);
  const [pathFilter, setPathFilter] = useState("");
  const [appliedPrefix, setAppliedPrefix] = useState("");
  const [methodFilter, setMethodFilter] = useState<"ast" | "fallback" | null>(null);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const searchInputId = useId();

  const repoId = resolved.repoId;

  const filesQuery = useQuery({
    queryKey: ["repo-files", repoId, appliedPrefix, methodFilter],
    queryFn: ({ signal }) =>
      listRepoFiles(
        repoId!,
        {
          path_prefix: appliedPrefix || null,
          method: methodFilter,
          limit: 100,
        },
        signal,
      ),
    enabled: Boolean(repoId),
    retry: false,
  });

  const files: FileSummary[] = useMemo(
    () => filesQuery.data?.items ?? [],
    [filesQuery.data?.items],
  );

  useEffect(() => {
    const firstFile = files[0];
    if (!selectedPath && firstFile) {
      setSelectedPath(firstFile.path);
    } else if (selectedPath && firstFile && !files.some((f) => f.path === selectedPath)) {
      setSelectedPath(firstFile.path);
    }
  }, [files, selectedPath]);

  const chunksQuery = useQuery({
    queryKey: ["file-chunks", repoId, selectedPath],
    queryFn: ({ signal }) => fetchFileChunks(repoId!, selectedPath!, signal),
    enabled: Boolean(repoId && selectedPath),
    retry: false,
  });

  if (resolved.isLoading) {
    return (
      <main id="main-content" className="page">
        <LoadingSkeleton lines={5} label="Loading repository files" />
      </main>
    );
  }

  if (resolved.isError) {
    return <ErrorPage kind="not_found" error={resolved.error} />;
  }

  const summary = filesQuery.data?.summary;
  const totalParsed = (summary?.ast_files ?? 0) + (summary?.fallback_files ?? 0);
  const astPercent = totalParsed > 0 ? Math.round(((summary?.ast_files ?? 0) / totalParsed) * 100) : 100;
  const fallbackPercent = totalParsed > 0 ? 100 - astPercent : 0;

  return (
    <main id="main-content" className="page">
      <div className="page-header">
        <div>
          <h1 className="h1-page">Chunk Inspector</h1>
          <p style={{ margin: 0, color: "var(--text-muted)", fontSize: "14px" }}>
            Inspect syntax-aware AST symbols versus line-based fallback splits for{" "}
            <span className="mono">{resolved.slug}</span>.
          </p>
        </div>
      </div>

      {summary ? (
        <div className="inline-alert inline-alert--neutral tabular-nums" style={{ marginBottom: "24px" }}>
          <span>
            {astPercent}% of code files parsed into complete AST functions and classes (
            {formatCount(summary.ast_files)}); {fallbackPercent}% used line-based fallback (
            {formatCount(summary.fallback_files)}).
          </span>
        </div>
      ) : null}

      {filesQuery.isError ? (
        <ErrorBanner error={filesQuery.error} onRetry={() => void filesQuery.refetch()} />
      ) : (
        <div className="inspector-grid">
          <section className="panel panel--compact" aria-label="Repository file list">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setAppliedPrefix(pathFilter.trim());
              }}
              style={{ display: "grid", gap: "8px", marginBottom: "12px" }}
            >
              <label htmlFor={searchInputId} className="sr-only">
                Filter files by path prefix
              </label>
              <div style={{ display: "flex", gap: "6px" }}>
                <input
                  id={searchInputId}
                  type="text"
                  className="input input--mono"
                  placeholder="Filter path prefix…"
                  value={pathFilter}
                  onChange={(e) => setPathFilter(e.target.value)}
                />
                <button type="submit" className="icon-btn" aria-label="Search files" title="Filter">
                  <SearchIcon />
                </button>
              </div>

              <div className="chip-row" role="group" aria-label="Filter by chunking method">
                <button
                  type="button"
                  className={`filter-chip ${methodFilter === null ? "filter-chip--selected" : ""}`}
                  onClick={() => setMethodFilter(null)}
                >
                  All
                </button>
                <button
                  type="button"
                  className={`filter-chip ${methodFilter === "ast" ? "filter-chip--selected" : ""}`}
                  onClick={() => setMethodFilter("ast")}
                >
                  AST
                </button>
                <button
                  type="button"
                  className={`filter-chip ${methodFilter === "fallback" ? "filter-chip--selected" : ""}`}
                  onClick={() => setMethodFilter("fallback")}
                >
                  Fallback
                </button>
              </div>
            </form>

            {filesQuery.isLoading ? (
              <LoadingSkeleton lines={6} label="Loading files" />
            ) : files.length === 0 ? (
              <div style={{ fontSize: "13px", color: "var(--text-muted)" }}>
                No published files match the current filter.
              </div>
            ) : (
              <div className="file-list">
                {files.map((file) => (
                  <button
                    key={file.path}
                    type="button"
                    className={`file-row ${selectedPath === file.path ? "file-row--active" : ""}`}
                    onClick={() => setSelectedPath(file.path)}
                    title={file.path}
                  >
                    <span className="mono" style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}>
                      {middleTruncatePath(file.path, 32)}
                    </span>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: "6px", flexShrink: 0 }}>
                      <StatusBadge status={file.chunking_method} />
                      <span className="tabular-nums" style={{ color: "var(--text-muted)", fontSize: "12px" }}>
                        {formatCount(file.chunk_count)}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            )}
          </section>

          <section style={{ display: "grid", gap: "12px" }} aria-label="Chunks in selected file">
            {!selectedPath ? (
              <EmptyState
                title="Select a file to inspect chunks."
                description="Choose any file on the left to examine how CodeTrace split it into AST units."
              />
            ) : chunksQuery.isLoading ? (
              <div className="panel">
                <LoadingSkeleton lines={5} label="Loading chunks" />
              </div>
            ) : chunksQuery.isError ? (
              <ErrorBanner error={chunksQuery.error} onRetry={() => void chunksQuery.refetch()} />
            ) : chunksQuery.data ? (
              <>
                <div style={{ fontSize: "14px", fontWeight: 600 }} className="mono">
                  {chunksQuery.data.path}
                </div>
                {chunksQuery.data.items.map((chunk) => (
                  <article key={chunk.chunk_index} className="chunk-card">
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
                      <span className="mono" style={{ fontWeight: 600, fontSize: "14px" }}>
                        {chunk.qualified_symbol_name ?? chunk.symbol_name ?? `Chunk #${chunk.chunk_index}`}
                      </span>
                      <div style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
                        {chunk.symbol_kind ? (
                          <span className="badge badge--neutral">{chunk.symbol_kind}</span>
                        ) : null}
                        <StatusBadge status={chunk.chunking_method} />
                      </div>
                    </div>

                    <div className="chunk-card__meta tabular-nums">
                      {chunk.parent_symbol ? (
                        <span>
                          Parent: <span className="mono">{chunk.parent_symbol}</span>
                        </span>
                      ) : null}
                      {chunk.start_line && chunk.end_line ? (
                        <span>
                          Lines {chunk.start_line}–{chunk.end_line}
                        </span>
                      ) : null}
                      <span>{formatCount(chunk.token_count)} tokens</span>
                    </div>

                    <details>
                      <summary style={{ cursor: "pointer", fontSize: "13px", color: "var(--accent)" }}>
                        View chunk source
                      </summary>
                      <CodeBlock
                        code={chunk.text}
                        headerLabel={middleTruncatePath(chunksQuery.data.path, 40)}
                        startLine={chunk.start_line ?? 1}
                      />
                    </details>
                  </article>
                ))}
              </>
            ) : null}
          </section>
        </div>
      )}
    </main>
  );
}
