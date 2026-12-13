import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import {
  ApiClientError,
  deleteRepo,
  formatApiErrorMessage,
  triggerReindex,
} from "../api/client";
import { ConfirmDeleteRepoDialog } from "../components/ConfirmDialog";
import { CopyIcon, RefreshIcon, TrashIcon } from "../components/Icons";
import { ErrorBanner, LoadingSkeleton, StatusBadge } from "../components/States";
import { useToast } from "../components/Toast";
import { useResolvedRepo } from "../hooks/useResolvedRepo";
import { useSession } from "../hooks/useSession";
import { formatAbsoluteTime, formatCount, formatRelativeTime, shortSha } from "../lib/format";
import { ErrorPage } from "./ErrorPage";

export function SettingsPage({ isSample = false }: { isSample?: boolean }) {
  const resolved = useResolvedRepo(isSample);
  const { user, getLoginUrl } = useSession();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const repoId = resolved.repoId;
  const isReadOnlySample = resolved.isSampleMode || !resolved.canMutate;

  const reindexMutation = useMutation({
    mutationFn: () => triggerReindex(repoId!),
    onSuccess: async () => {
      showToast("Incremental re-index queued");
      await queryClient.invalidateQueries({ queryKey: ["repo", repoId] });
      navigate(`/repos/${repoId}/indexing`);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: () => deleteRepo(repoId!),
    onSuccess: async () => {
      setDeleteOpen(false);
      showToast("Repository deleted");
      await queryClient.invalidateQueries({ queryKey: ["repos"] });
      await queryClient.invalidateQueries({ queryKey: ["usage"] });
      navigate("/repos", { replace: true });
    },
    onError: (err) => {
      setDeleteError(
        err instanceof ApiClientError ? formatApiErrorMessage(err) : "Failed to delete repository.",
      );
    },
  });

  if (resolved.isLoading) {
    return (
      <main id="main-content" className="page page--reading">
        <LoadingSkeleton lines={5} label="Loading repository settings" />
      </main>
    );
  }

  if (resolved.isError) {
    return <ErrorPage kind="not_found" error={resolved.error} />;
  }

  const copySha = async () => {
    if (!resolved.indexedSha) return;
    try {
      await navigator.clipboard.writeText(resolved.indexedSha);
      showToast("Copied to clipboard");
    } catch {
      showToast("Copy unavailable");
    }
  };

  return (
    <main id="main-content" className="page page--reading" style={{ display: "grid", gap: "24px" }}>
      <div>
        <h1 className="h1-page">Repository settings</h1>
        <p style={{ margin: 0, color: "var(--text-muted)" }} className="mono">
          {resolved.slug}
        </p>
      </div>

      {isReadOnlySample ? (
        <div className="inline-alert inline-alert--neutral">
          <div style={{ flex: 1 }}>
            <strong>Sample repository is read-only.</strong> Re-indexing and deletion apply only to
            your own indexed repositories.{" "}
            {!user ? (
              <a href={getLoginUrl("/repos")}>Sign in with GitHub</a>
            ) : (
              <Link to="/repos">View your repositories</Link>
            )}
          </div>
        </div>
      ) : null}

      <section className="panel" style={{ display: "grid", gap: "16px" }}>
        <h2 className="h2-section" style={{ margin: 0 }}>
          Index metadata
        </h2>

        <dl
          style={{
            margin: 0,
            display: "grid",
            gridTemplateColumns: "160px 1fr",
            gap: "12px 16px",
            fontSize: "14px",
          }}
        >
          <dt style={{ color: "var(--text-muted)" }}>Status</dt>
          <dd style={{ margin: 0 }}>
            <StatusBadge status={resolved.status ?? "unknown"} />
          </dd>

          <dt style={{ color: "var(--text-muted)" }}>Indexed commit</dt>
          <dd style={{ margin: 0, display: "flex", alignItems: "center", gap: "6px" }}>
            <span className="mono" title={resolved.indexedSha ?? undefined}>
              {shortSha(resolved.indexedSha)}
            </span>
            {resolved.indexedSha ? (
              <button
                type="button"
                className="icon-btn icon-btn--sm"
                onClick={() => void copySha()}
                aria-label="Copy commit SHA"
                title="Copy full SHA"
              >
                <CopyIcon />
              </button>
            ) : null}
          </dd>

          <dt style={{ color: "var(--text-muted)" }}>Files indexed</dt>
          <dd style={{ margin: 0 }} className="tabular-nums">
            {resolved.filesCount !== null ? formatCount(resolved.filesCount) : "—"}
          </dd>

          <dt style={{ color: "var(--text-muted)" }}>Published chunks</dt>
          <dd style={{ margin: 0 }} className="tabular-nums">
            {resolved.chunksCount !== null ? formatCount(resolved.chunksCount) : "—"}
          </dd>

          <dt style={{ color: "var(--text-muted)" }}>Last indexed</dt>
          <dd style={{ margin: 0 }} title={formatAbsoluteTime(resolved.lastIndexedAt)}>
            {formatRelativeTime(resolved.lastIndexedAt)}
          </dd>
        </dl>

        {!isReadOnlySample ? (
          <div style={{ display: "grid", gap: "12px", paddingTop: "8px", borderTop: "1px solid var(--border)" }}>
            {reindexMutation.isError ? <ErrorBanner error={reindexMutation.error} /> : null}
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "12px" }}>
              <span style={{ fontSize: "13px", color: "var(--text-muted)" }}>
                Incremental re-index reuses unchanged chunk embeddings. Limit: 1 per hour.
              </span>
              <button
                type="button"
                className="btn btn--secondary"
                disabled={reindexMutation.isPending || resolved.status !== "ready"}
                onClick={() => reindexMutation.mutate()}
              >
                <RefreshIcon />
                <span>{reindexMutation.isPending ? "Queuing…" : "Re-index repository"}</span>
              </button>
            </div>
          </div>
        ) : null}
      </section>

      {!isReadOnlySample ? (
        <section className="panel panel--danger" style={{ display: "grid", gap: "12px" }}>
          <h2 className="h2-section" style={{ margin: 0, color: "var(--danger-fg)" }}>
            Danger zone
          </h2>
          <p style={{ margin: 0, fontSize: "14px", color: "var(--text-muted)" }}>
            Deleting this repository permanently removes all indexed chunks, conversation threads,
            and generated guides.
          </p>
          <div>
            <button
              type="button"
              className="btn btn--danger"
              onClick={() => {
                setDeleteError(null);
                setDeleteOpen(true);
              }}
            >
              <TrashIcon />
              <span>Delete repository</span>
            </button>
          </div>
        </section>
      ) : null}

      <ConfirmDeleteRepoDialog
        open={deleteOpen}
        repoSlug={resolved.slug}
        isDeleting={deleteMutation.isPending}
        error={deleteError}
        onClose={() => setDeleteOpen(false)}
        onConfirm={() => deleteMutation.mutate()}
      />
    </main>
  );
}
