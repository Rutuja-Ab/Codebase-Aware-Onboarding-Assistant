import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchCitation } from "../api/client";
import { middleTruncatePath, shortSha } from "../lib/format";
import { CodeBlock } from "./CodeBlock";
import { CopyIcon, ExternalLinkIcon, XIcon } from "./Icons";
import type { SourceCitationItem } from "./MarkdownWithCitations";
import { ErrorBanner, LoadingSkeleton, SourceTypeTag } from "./States";
import { useToast } from "./Toast";

interface SourceViewerProps {
  citation: SourceCitationItem | null;
  repoSha?: string | null;
  variant?: "workspace" | "drawer";
  onClose: () => void;
}

export function SourceViewer({
  citation,
  repoSha,
  variant = "workspace",
  onClose,
}: SourceViewerProps) {
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const { showToast } = useToast();

  const shouldFetch = Boolean(citation?.id && !citation.snippet);
  const detailQuery = useQuery({
    queryKey: ["citation", citation?.id],
    queryFn: ({ signal }) => fetchCitation(citation!.id!, signal),
    enabled: shouldFetch,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!citation) return;
    headingRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [citation, onClose]);

  if (!citation) return null;

  const resolved = detailQuery.data ?? citation;
  const snippet = detailQuery.data?.snippet ?? citation.snippet ?? null;
  const displayPath = resolved.file_path ?? resolved.label;
  const effectiveSha = resolved.commit_sha ?? repoSha ?? null;

  const handleCopySha = async () => {
    if (!effectiveSha) return;
    try {
      await navigator.clipboard.writeText(effectiveSha);
      showToast("Copied to clipboard");
    } catch {
      showToast("Copy unavailable");
    }
  };

  return (
    <aside
      className={`source-viewer ${variant === "workspace" ? "source-viewer--workspace" : ""}`}
      aria-label="Source viewer"
    >
      <div className="source-viewer__header">
        <div style={{ display: "grid", gap: "8px", minWidth: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
            <span className="citation-chip" style={{ margin: 0 }}>
              [{resolved.ordinal}]
            </span>
            <SourceTypeTag type={resolved.source_type} />
          </div>
          <h2
            ref={headingRef}
            tabIndex={-1}
            className="mono"
            title={displayPath}
            style={{
              margin: 0,
              fontSize: "14px",
              lineHeight: "20px",
              fontWeight: 600,
              wordBreak: "break-word",
            }}
          >
            {resolved.file_path ? middleTruncatePath(resolved.file_path, 46) : displayPath}
          </h2>
          <div style={{ fontSize: "12px", color: "var(--text-muted)" }} className="tabular-nums">
            {resolved.start_line && resolved.end_line
              ? `Lines ${resolved.start_line}–${resolved.end_line}`
              : resolved.label}
          </div>
        </div>

        <button
          type="button"
          className="icon-btn icon-btn--sm"
          onClick={onClose}
          aria-label="Close source viewer"
          title="Close (Esc)"
        >
          <XIcon />
        </button>
      </div>

      {detailQuery.isLoading ? (
        <LoadingSkeleton lines={5} label="Loading source snippet" />
      ) : detailQuery.isError ? (
        <ErrorBanner
          error={detailQuery.error}
          fallbackMessage="Unable to load source snippet."
          onRetry={() => void detailQuery.refetch()}
        />
      ) : snippet ? (
        <CodeBlock
          code={snippet}
          headerLabel={resolved.file_path ? middleTruncatePath(resolved.file_path, 36) : resolved.label}
          startLine={resolved.start_line ?? 1}
          highlightStart={resolved.start_line}
          highlightEnd={resolved.end_line}
        />
      ) : (
        <div className="inline-alert inline-alert--neutral">
          No source snippet stored for this reference.
        </div>
      )}

      <div className="source-viewer__footer">
        <div style={{ display: "inline-flex", alignItems: "center", gap: "6px", color: "var(--text-muted)" }}>
          {effectiveSha ? (
            <>
              <span className="mono" title={effectiveSha}>
                {shortSha(effectiveSha)}
              </span>
              <button
                type="button"
                className="icon-btn icon-btn--sm"
                onClick={() => void handleCopySha()}
                aria-label="Copy commit SHA"
                title="Copy full SHA"
              >
                <CopyIcon />
              </button>
            </>
          ) : (
            <span>Indexed snapshot</span>
          )}
        </div>

        {resolved.github_url ? (
          <a
            href={resolved.github_url}
            target="_blank"
            rel="noopener noreferrer"
            style={{ display: "inline-flex", alignItems: "center", gap: "4px", fontSize: "13px" }}
          >
            <span>Open on GitHub</span>
            <ExternalLinkIcon />
            <span className="sr-only">(opens in new tab)</span>
          </a>
        ) : null}
      </div>
    </aside>
  );
}
