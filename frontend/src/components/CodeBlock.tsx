import { Fragment } from "react";
import { CopyIcon } from "./Icons";
import { useToast } from "./Toast";

const KEYWORDS = new Set([
  "def",
  "class",
  "return",
  "import",
  "from",
  "as",
  "if",
  "elif",
  "else",
  "for",
  "while",
  "try",
  "except",
  "finally",
  "with",
  "raise",
  "async",
  "await",
  "yield",
  "const",
  "let",
  "var",
  "function",
  "export",
  "default",
  "interface",
  "type",
  "struct",
  "enum",
  "namespace",
  "template",
  "typename",
  "public",
  "private",
  "protected",
  "virtual",
  "override",
  "bool",
  "int",
  "void",
  "auto",
  "in",
  "not",
  "and",
  "or",
]);

const LITERALS = new Set(["True", "False", "None", "true", "false", "null", "undefined", "nullptr"]);

const TOKEN_RE =
  /(#.*$|\/\/.*$|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;

function highlightLineTokens(line: string) {
  const nodes: React.ReactNode[] = [];
  let cursor = 0;
  TOKEN_RE.lastIndex = 0;
  let match: RegExpExecArray | null = TOKEN_RE.exec(line);
  let keyIdx = 0;

  while (match !== null) {
    if (match.index > cursor) {
      nodes.push(<Fragment key={`p-${keyIdx++}`}>{line.slice(cursor, match.index)}</Fragment>);
    }
    const token = match[0];
    if (token.startsWith("#") || token.startsWith("//")) {
      nodes.push(
        <span key={`c-${keyIdx++}`} className="syn-comment">
          {token}
        </span>,
      );
    } else if (
      token.startsWith('"') ||
      token.startsWith("'") ||
      token.startsWith("`") ||
      /^\d/.test(token) ||
      LITERALS.has(token)
    ) {
      nodes.push(
        <span key={`l-${keyIdx++}`} className="syn-literal">
          {token}
        </span>,
      );
    } else if (KEYWORDS.has(token)) {
      nodes.push(
        <span key={`k-${keyIdx++}`} className="syn-keyword">
          {token}
        </span>,
      );
    } else {
      nodes.push(<Fragment key={`i-${keyIdx++}`}>{token}</Fragment>);
    }
    cursor = match.index + token.length;
    match = TOKEN_RE.exec(line);
  }

  if (cursor < line.length) {
    nodes.push(<Fragment key={`t-${keyIdx++}`}>{line.slice(cursor)}</Fragment>);
  }
  return nodes.length > 0 ? nodes : " ";
}

interface CodeBlockProps {
  code: string;
  headerLabel?: string;
  startLine?: number | null;
  highlightStart?: number | null;
  highlightEnd?: number | null;
}

export function CodeBlock({
  code,
  headerLabel,
  startLine = 1,
  highlightStart,
  highlightEnd,
}: CodeBlockProps) {
  const { showToast } = useToast();
  const baseLine = startLine && startLine >= 1 ? startLine : 1;
  const lines = code.replace(/\r\n/g, "\n").split("\n");

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      showToast("Copied to clipboard");
    } catch {
      showToast("Copy unavailable");
    }
  };

  return (
    <div className="code-block">
      <div className="code-block__header">
        <span className="mono">{headerLabel ?? "code"}</span>
        <button
          type="button"
          className="btn btn--ghost btn--sm"
          onClick={() => void handleCopy()}
          aria-label="Copy code snippet"
        >
          <CopyIcon />
          <span>Copy</span>
        </button>
      </div>
      <div className="code-block__scroll" tabIndex={0} role="region" aria-label={headerLabel ?? "Code snippet"}>
        {lines.map((line, index) => {
          const lineNumber = baseLine + index;
          const isHighlighted =
            highlightStart !== null &&
            highlightStart !== undefined &&
            lineNumber >= highlightStart &&
            lineNumber <= (highlightEnd ?? highlightStart);
          return (
            <div
              key={index}
              className={`code-line ${isHighlighted ? "code-line--highlighted" : ""}`}
            >
              <span className="code-line__num" aria-hidden="true">
                {lineNumber}
              </span>
              <span className="code-line__text">{highlightLineTokens(line)}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
