import type { ReactNode } from "react";
import { ApiClientError, formatApiErrorMessage } from "../api/client";
import { formatResetTime } from "../lib/format";
import {
  AlertIcon,
  CheckIcon,
  ClockIcon,
  CodeIcon,
  CommitIcon,
  DocIcon,
  FolderEmptyIcon,
  IssueIcon,
} from "./Icons";

export function Spinner({ label }: { label?: string }) {
  return <span className="spinner" role={label ? "status" : undefined} aria-label={label} />;
}

export function LoadingSkeleton({
  lines = 3,
  label = "Loading",
}: {
  lines?: number;
  label?: string;
}) {
  return (
    <div aria-busy="true" aria-label={label} style={{ display: "grid", gap: "8px" }}>
      {Array.from({ length: lines }).map((_, idx) => (
        <div
          key={idx}
          className="skeleton-line"
          style={{ width: idx === lines - 1 ? "68%" : "100%" }}
        />
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  actions,
}: {
  title: string;
  description: string;
  actions?: ReactNode;
}) {
  return (
    <section className="panel">
      <div
        style={{
          width: "32px",
          height: "32px",
          borderRadius: "var(--radius-sm)",
          background: "var(--accent-2-subtle)",
          color: "var(--accent-2-text)",
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          marginBottom: "12px",
        }}
        aria-hidden="true"
      >
        <FolderEmptyIcon size={20} />
      </div>
      <h2 className="h2-section" style={{ marginBottom: "8px" }}>
        {title}
      </h2>
      <p style={{ margin: "0 0 16px", color: "var(--text-muted)" }}>{description}</p>
      {actions ? (
        <div style={{ display: "flex", gap: "12px", flexWrap: "wrap" }}>{actions}</div>
      ) : null}
    </section>
  );
}

export function ErrorBanner({
  error,
  fallbackMessage = "Something went wrong.",
  onRetry,
}: {
  error: unknown;
  fallbackMessage?: string;
  onRetry?: () => void;
}) {
  const message =
    error instanceof ApiClientError
      ? formatApiErrorMessage(error)
      : error instanceof Error
        ? error.message
        : fallbackMessage;

  return (
    <div className="inline-alert inline-alert--danger" role="alert">
      <span style={{ flexShrink: 0, marginTop: "2px" }}>
        <AlertIcon />
      </span>
      <div style={{ flex: 1 }}>
        <div>{message}</div>
        {onRetry ? (
          <div style={{ marginTop: "8px" }}>
            <button type="button" className="btn btn--secondary btn--sm" onClick={onRetry}>
              Try again
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const normalized = status.toLowerCase();
  if (
    normalized === "ready" ||
    normalized === "succeeded" ||
    normalized === "complete" ||
    normalized === "ast"
  ) {
    return (
      <span className="badge badge--success">
        <CheckIcon />
        <span>{status}</span>
      </span>
    );
  }
  if (normalized === "indexing" || normalized === "running" || normalized === "generating") {
    return (
      <span className="badge badge--accent">
        <Spinner />
        <span>{status}</span>
      </span>
    );
  }
  if (normalized === "heading") {
    return (
      <span className="badge badge--accent">
        <DocIcon />
        <span>{status}</span>
      </span>
    );
  }
  if (normalized === "fallback" || normalized === "mixed" || normalized === "incomplete") {
    return (
      <span className="badge badge--warning">
        <AlertIcon />
        <span>{status}</span>
      </span>
    );
  }
  if (normalized === "failed") {
    return (
      <span className="badge badge--danger">
        <AlertIcon />
        <span>{status}</span>
      </span>
    );
  }
  return (
    <span className="badge badge--neutral">
      <ClockIcon />
      <span>{status}</span>
    </span>
  );
}

export function SourceTypeTag({ type }: { type: string }) {
  const normalized = type.toLowerCase();
  if (normalized === "doc") {
    return (
      <span className="source-tag source-tag--doc">
        <DocIcon />
        <span>Doc</span>
      </span>
    );
  }
  if (normalized === "commit") {
    return (
      <span className="source-tag source-tag--commit">
        <CommitIcon />
        <span>Commit</span>
      </span>
    );
  }
  if (normalized === "issue" || normalized === "pr") {
    return (
      <span className="source-tag source-tag--issue">
        <IssueIcon />
        <span>{normalized === "pr" ? "PR" : "Issue / PR"}</span>
      </span>
    );
  }
  return (
    <span className="source-tag source-tag--code">
      <CodeIcon />
      <span>Code</span>
    </span>
  );
}

export function QuotaIndicator({
  remaining,
  resetsAt,
}: {
  remaining: number;
  resetsAt?: string;
}) {
  const isLow = remaining > 0 && remaining <= 5;
  const isEmpty = remaining <= 0;
  const text = isEmpty
    ? `0 questions left today (resets ${formatResetTime(resetsAt)})`
    : `${remaining} question${remaining === 1 ? "" : "s"} left today`;

  return (
    <span
      className="tabular-nums"
      style={{
        fontSize: "12px",
        lineHeight: "16px",
        color: isEmpty ? "var(--danger-fg)" : isLow ? "var(--warning-fg)" : "var(--text-muted)",
        fontWeight: isLow || isEmpty ? 500 : 400,
      }}
    >
      {text}
    </span>
  );
}

export interface StageStepView {
  key: string;
  label: string;
  state: "done" | "active" | "pending" | "failed";
  detail?: string | null;
}

export function ProgressStages({ stages }: { stages: StageStepView[] }) {
  return (
    <ol className="progress-stages" aria-live="polite">
      {stages.map((stage) => (
        <li key={stage.key} className="progress-stage">
          <div className="progress-stage__left">
            <span
              style={{
                display: "inline-flex",
                color:
                  stage.state === "done"
                    ? "var(--success-fg)"
                    : stage.state === "failed"
                      ? "var(--danger-fg)"
                      : stage.state === "active"
                        ? "var(--accent)"
                        : "var(--text-muted)",
              }}
            >
              {stage.state === "done" ? (
                <CheckIcon />
              ) : stage.state === "failed" ? (
                <AlertIcon />
              ) : stage.state === "active" ? (
                <Spinner />
              ) : (
                <ClockIcon />
              )}
            </span>
            <span style={{ fontWeight: stage.state === "active" ? 600 : 500, fontSize: "14px" }}>
              {stage.label}
            </span>
          </div>
          {stage.detail ? (
            <span className="tabular-nums" style={{ fontSize: "12px", color: "var(--text-muted)" }}>
              {stage.detail}
            </span>
          ) : null}
        </li>
      ))}
    </ol>
  );
}
