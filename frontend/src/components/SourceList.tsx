import { middleTruncatePath, shortSha } from "../lib/format";
import type { SourceCitationItem } from "./MarkdownWithCitations";
import { SourceTypeTag } from "./States";

function formatSourceLocation(citation: SourceCitationItem): string {
  if (citation.file_path) {
    const displayPath = middleTruncatePath(citation.file_path, 48);
    if (citation.start_line && citation.end_line) {
      return `${displayPath}:${citation.start_line}-${citation.end_line}`;
    }
    return displayPath;
  }
  if (citation.commit_sha) {
    return `commit ${shortSha(citation.commit_sha)}`;
  }
  if (citation.issue_number) {
    return `#${citation.issue_number}`;
  }
  return citation.label;
}

export function SourceList({
  citations,
  onSelect,
}: {
  citations: SourceCitationItem[];
  onSelect: (citation: SourceCitationItem, triggerEl: HTMLElement | null) => void;
}) {
  if (citations.length === 0) {
    return null;
  }

  return (
    <div className="source-list" aria-label="Sources">
      <div style={{ fontSize: "12px", fontWeight: 500, color: "var(--text-muted)" }}>Sources</div>
      {citations.map((citation) => (
        <button
          key={`${citation.ordinal}-${citation.id ?? citation.label}`}
          type="button"
          className="source-item"
          onClick={(event) => onSelect(citation, event.currentTarget)}
          title={citation.file_path ?? citation.label}
        >
          <span className="citation-chip" style={{ margin: 0 }}>
            [{citation.ordinal}]
          </span>
          <SourceTypeTag type={citation.source_type} />
          <span className="mono">{formatSourceLocation(citation)}</span>
        </button>
      ))}
    </div>
  );
}
