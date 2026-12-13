import { createElement, Fragment, useMemo, type ReactNode } from "react";
import type { CitationSummary } from "../api/client";
import { middleTruncatePath, shortSha } from "../lib/format";
import { renderSafeMarkdownHtml } from "../lib/markdown";

export interface SourceCitationItem {
  id?: string | null;
  ordinal: number;
  label: string;
  source_type: string;
  file_path?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  commit_sha?: string | null;
  issue_number?: number | null;
  github_url?: string | null;
  snippet?: string | null;
}

export function formatCitationTooltip(citation: SourceCitationItem): string {
  if (citation.file_path) {
    const truncated = middleTruncatePath(citation.file_path, 38);
    if (citation.start_line && citation.end_line) {
      return `${truncated}:${citation.start_line}-${citation.end_line}`;
    }
    return truncated;
  }
  if (citation.commit_sha) {
    return `commit ${shortSha(citation.commit_sha)}`;
  }
  if (citation.issue_number) {
    return `#${citation.issue_number}`;
  }
  return citation.label;
}

function renderTextWithMarkers(
  text: string,
  citationsByOrdinal: Map<number, SourceCitationItem>,
  onSelectCitation?: (citation: SourceCitationItem, triggerEl: HTMLElement | null) => void,
  keyPrefix = "txt",
): ReactNode {
  const parts = text.split(/(\[\d+\])/g);
  if (parts.length === 1) {
    return text;
  }
  return parts.map((part, idx) => {
    const match = /^\[(\d+)\]$/.exec(part);
    if (!match || !match[1]) {
      return <Fragment key={`${keyPrefix}-${idx}`}>{part}</Fragment>;
    }
    const ordinal = Number.parseInt(match[1], 10);
    const citation = citationsByOrdinal.get(ordinal);
    if (!citation) {
      return <Fragment key={`${keyPrefix}-${idx}`}>{part}</Fragment>;
    }
    const tooltip = formatCitationTooltip(citation);
    return (
      <span key={`${keyPrefix}-${idx}`} className="citation-wrap">
        <button
          type="button"
          className="citation-chip"
          aria-label={`Source ${ordinal}: ${tooltip}`}
          onClick={(event) => onSelectCitation?.(citation, event.currentTarget)}
        >
          [{ordinal}]
        </button>
        <span className="citation-tooltip" role="tooltip">
          {tooltip}
        </span>
      </span>
    );
  });
}

function domNodeToReact(
  node: Node,
  citationsByOrdinal: Map<number, SourceCitationItem>,
  onSelectCitation: ((citation: SourceCitationItem, triggerEl: HTMLElement | null) => void) | undefined,
  inCode: boolean,
  key: string,
): ReactNode {
  if (node.nodeType === Node.TEXT_NODE) {
    const text = node.textContent ?? "";
    if (inCode || citationsByOrdinal.size === 0) {
      return text;
    }
    return renderTextWithMarkers(text, citationsByOrdinal, onSelectCitation, key);
  }

  if (node.nodeType !== Node.ELEMENT_NODE) {
    return null;
  }

  const el = node as HTMLElement;
  const tag = el.tagName.toLowerCase();
  const nextInCode = inCode || tag === "code" || tag === "pre";
  const children = Array.from(el.childNodes).map((child, idx) =>
    domNodeToReact(child, citationsByOrdinal, onSelectCitation, nextInCode, `${key}-${idx}`),
  );

  const props: Record<string, unknown> = { key };
  if (tag === "h2") {
    const slug = (el.textContent ?? "")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "");
    if (slug) props.id = slug;
  } else if (tag === "a") {
    const href = el.getAttribute("href");
    if (href) {
      props.href = href;
      props.target = "_blank";
      props.rel = "noopener noreferrer";
    }
  } else if (tag === "th" || tag === "td") {
    const align = el.getAttribute("align");
    if (align) props.align = align;
  } else if (tag === "ol") {
    const start = el.getAttribute("start");
    if (start) props.start = Number.parseInt(start, 10) || undefined;
  }

  return createElement(tag, props, ...children);
}

interface MarkdownWithCitationsProps {
  markdown: string;
  citations?: (CitationSummary | SourceCitationItem)[];
  onSelectCitation?: (citation: SourceCitationItem, triggerEl: HTMLElement | null) => void;
  className?: string;
}

export function MarkdownWithCitations({
  markdown,
  citations = [],
  onSelectCitation,
  className,
}: MarkdownWithCitationsProps) {
  const sanitizedHtml = useMemo(() => renderSafeMarkdownHtml(markdown), [markdown]);

  const citationsByOrdinal = useMemo(() => {
    const map = new Map<number, SourceCitationItem>();
    for (const c of citations) {
      map.set(c.ordinal, c);
    }
    return map;
  }, [citations]);

  const contentNodes = useMemo(() => {
    if (!sanitizedHtml || typeof document === "undefined") {
      return null;
    }
    const container = document.createElement("div");
    container.innerHTML = sanitizedHtml;
    return Array.from(container.childNodes).map((child, idx) =>
      domNodeToReact(child, citationsByOrdinal, onSelectCitation, false, `root-${idx}`),
    );
  }, [sanitizedHtml, citationsByOrdinal, onSelectCitation]);

  const combinedClass = className ? `markdown-body ${className}` : "markdown-body";
  return <div className={combinedClass}>{contentNodes}</div>;
}
