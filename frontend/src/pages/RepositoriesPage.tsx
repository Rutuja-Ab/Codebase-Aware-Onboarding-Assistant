import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  deleteRepo,
  fetchUsage,
  listRepos,
  type RepositorySummary,
} from "../api/client";
import { ConfirmDeleteRepoDialog } from "../components/ConfirmDialog";
import { CopyIcon, PlusIcon, SettingsIcon, TrashIcon } from "../components/Icons";
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  StatusBadge,
} from "../components/States";
import { useToast } from "../components/Toast";
import { formatAbsoluteTime, formatCount, formatRelativeTime, shortSha } from "../lib/format";

export function RepositoriesPage() {
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [deleteTarget, setDeleteTarget] = useState<RepositorySummary | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const reposQuery = useQuery({
    queryKey: ["repos"],
    queryFn: ({ signal }) => listRepos({ limit: 50 }, signal),
  });

  const usageQuery = useQuery({
    queryKey: ["usage"],
    queryFn: ({ signal }) => fetchUsage(signal),
    retry: false,
  });

  const deleteMutation = useMutation({
    mutationFn: (repoId: string) => deleteRepo(repoId),
    onSuccess: async () => {
      setDeleteTarget(null);
      setDeleteError(null);
      showToast("Repository deleted");
      await queryClient.invalidateQueries({ queryKey: ["repos"] });
      await queryClient.invalidateQueries({ queryKey: ["usage"] });
    },
    onError: (err) => {
      setDeleteError(err instanceof Error ? err.message : "Failed to delete repository.");
    },
  });

  const repos = reposQuery.data?.items ?? [];
  const repoQuota = usageQuery.data?.repos;

  const copySha = async (sha: string) => {
    try {
      await navigator.clipboard.writeText(sha);
      showToast("Copied to clipboard");
    } catch {
      showToast("Copy unavailable");
    }
  };

  return (
    <main id="main-content" className="page">
      <div className="page-header">
        <div>
          <h1 className="h1-page">Repositories</h1>
          {repoQuota ? (
            <p className="tabular-nums" style={{ margin: 0, fontSize: "14px", color: "var(--text-muted)" }}>
              {repoQuota.used} of {repoQuota.limit} repositories indexed
            </p>
          ) : null}
        </div>
        <Link to="/repos/new" className="btn btn--primary">
          <PlusIcon />
          <span>Add repository</span>
        </Link>
      </div>

      {reposQuery.isLoading ? (
        <div className="panel">
          <LoadingSkeleton lines={5} label="Loading repositories" />
        </div>
      ) : reposQuery.isError ? (
        <ErrorBanner
          error={reposQuery.error}
          fallbackMessage="Unable to load repositories."
          onRetry={() => void reposQuery.refetch()}
        />
      ) : repos.length === 0 ? (
        <EmptyState
          title="No repositories indexed yet."
          description="Paste a public GitHub URL to parse its syntax tree and start asking questions."
          actions={
            <>
              <Link to="/repos/new" className="btn btn--primary">
                Add repository
              </Link>
              <Link to="/sample" className="btn btn--secondary">
                Explore sample repository
              </Link>
            </>
          }
        />
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Repository</th>
                <th scope="col">Status</th>
                <th scope="col">Chunks</th>
                <th scope="col">Commit</th>
                <th scope="col">Last indexed</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {repos.map((repo) => {
                const slug = `${repo.github_owner}/${repo.github_name}`;
                const targetHref =
                  repo.status === "ready" ? `/repos/${repo.id}` : `/repos/${repo.id}/indexing`;
                return (
                  <tr key={repo.id}>
                    <td>
                      <Link to={targetHref} className="mono" style={{ fontWeight: 500 }}>
                        {slug}
                      </Link>
                    </td>
                    <td>
                      <StatusBadge status={repo.status} />
                    </td>
                    <td className="tabular-nums">{formatCount(repo.counts.chunks)}</td>
                    <td>
                      {repo.indexed_sha ? (
                        <span style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}>
                          <span className="mono" title={repo.indexed_sha}>
                            {shortSha(repo.indexed_sha)}
                          </span>
                          <button
                            type="button"
                            className="icon-btn icon-btn--sm"
                            onClick={() => void copySha(repo.indexed_sha!)}
                            aria-label={`Copy commit SHA for ${slug}`}
                            title="Copy full SHA"
                          >
                            <CopyIcon />
                          </button>
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td title={formatAbsoluteTime(repo.last_indexed_at)}>
                      {formatRelativeTime(repo.last_indexed_at)}
                    </td>
                    <td>
                      <div style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}>
                        <Link
                          to={`/repos/${repo.id}/settings`}
                          className="icon-btn icon-btn--sm"
                          aria-label={`Settings for ${slug}`}
                          title="Settings"
                        >
                          <SettingsIcon />
                        </Link>
                        <button
                          type="button"
                          className="icon-btn icon-btn--sm"
                          onClick={() => {
                            setDeleteError(null);
                            setDeleteTarget(repo);
                          }}
                          aria-label={`Delete ${slug}`}
                          title="Delete repository"
                        >
                          <TrashIcon />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmDeleteRepoDialog
        open={deleteTarget !== null}
        repoSlug={deleteTarget ? `${deleteTarget.github_owner}/${deleteTarget.github_name}` : ""}
        isDeleting={deleteMutation.isPending}
        error={deleteError}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (deleteTarget) {
            deleteMutation.mutate(deleteTarget.id);
          }
        }}
      />
    </main>
  );
}
