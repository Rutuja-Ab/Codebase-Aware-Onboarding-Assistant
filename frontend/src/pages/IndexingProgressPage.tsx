import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { cancelJob, fetchJob, fetchRepoDetail, retryJob } from "../api/client";
import { StopIcon } from "../components/Icons";
import {
  ErrorBanner,
  LoadingSkeleton,
  ProgressStages,
  StatusBadge,
  type StageStepView,
} from "../components/States";
import { formatCount } from "../lib/format";
import { ErrorPage } from "./ErrorPage";

const PIPELINE_STEPS = [
  { key: "fetch", label: "Cloning repository" },
  { key: "chunk", label: "Parsing AST symbols" },
  { key: "embed", label: "Generating embeddings" },
  { key: "publish", label: "Building search index" },
] as const;

export function IndexingProgressPage() {
  const { id: repoId } = useParams<{ id: string }>();
  const queryClient = useQueryClient();

  const repoQuery = useQuery({
    queryKey: ["repo", repoId],
    queryFn: ({ signal }) => fetchRepoDetail(repoId!, signal),
    enabled: Boolean(repoId),
    refetchInterval: (query) => {
      const data = query.state.data;
      const jobStatus = data?.latest_job?.status;
      if (!data) return false;
      if (jobStatus === "queued" || jobStatus === "running" || data.status === "queued" || data.status === "indexing") {
        return 2000;
      }
      return false;
    },
  });

  const latestJobId = repoQuery.data?.latest_job?.id ?? null;

  const jobQuery = useQuery({
    queryKey: ["job", latestJobId],
    queryFn: ({ signal }) => fetchJob(latestJobId!, signal),
    enabled: Boolean(latestJobId),
    refetchInterval: (query) => {
      const status = query.state.data?.job.status;
      return status === "queued" || status === "running" ? 2000 : false;
    },
  });

  const retryMutation = useMutation({
    mutationFn: (jobId: string) => retryJob(jobId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["repo", repoId] });
      await queryClient.invalidateQueries({ queryKey: ["job", latestJobId] });
      await queryClient.invalidateQueries({ queryKey: ["repos"] });
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (jobId: string) => cancelJob(jobId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["repo", repoId] });
      await queryClient.invalidateQueries({ queryKey: ["job", latestJobId] });
      await queryClient.invalidateQueries({ queryKey: ["repos"] });
    },
  });

  if (repoQuery.isLoading) {
    return (
      <main id="main-content" className="page page--reading">
        <LoadingSkeleton lines={6} label="Loading indexing status" />
      </main>
    );
  }

  if (repoQuery.isError) {
    return <ErrorPage kind="not_found" error={repoQuery.error} />;
  }

  const repo = repoQuery.data;
  if (!repo) {
    return <ErrorPage kind="not_found" />;
  }

  const job = jobQuery.data?.job ?? repo.latest_job;
  const activeStageKey = job?.stage ?? null;
  const activeIndex = PIPELINE_STEPS.findIndex((s) => s.key === activeStageKey);

  const stages: StageStepView[] = PIPELINE_STEPS.map((step, index) => {
    if (job?.status === "succeeded") {
      return { key: step.key, label: step.label, state: "done" };
    }
    if (job?.status === "failed") {
      if (activeIndex === -1) {
        return { key: step.key, label: step.label, state: index === 0 ? "failed" : "pending" };
      }
      if (index < activeIndex) return { key: step.key, label: step.label, state: "done" };
      if (index === activeIndex) return { key: step.key, label: step.label, state: "failed" };
      return { key: step.key, label: step.label, state: "pending" };
    }
    if (job?.status === "queued" || activeIndex === -1) {
      return { key: step.key, label: step.label, state: "pending" };
    }
    if (index < activeIndex) {
      return { key: step.key, label: step.label, state: "done" };
    }
    if (index === activeIndex && job) {
      const detail =
        job.progress.total && job.progress.total > 0
          ? `${formatCount(job.progress.done)} of ${formatCount(job.progress.total)}`
          : null;
      return { key: step.key, label: step.label, state: "active", detail };
    }
    return { key: step.key, label: step.label, state: "pending" };
  });

  const slug = `${repo.github_owner}/${repo.github_name}`;
  const tickerText =
    job?.status === "succeeded"
      ? `Published ${formatCount(repo.counts.chunks)} chunks across ${formatCount(repo.counts.files)} files.`
      : job?.status === "failed"
        ? job.error?.message ?? "Indexing stopped on error."
        : job?.stage
          ? `Running stage: ${job.stage} (${formatCount(job.progress.done)}${
              job.progress.total ? ` / ${formatCount(job.progress.total)}` : ""
            })`
          : "Queued for worker pickup…";

  const isJobActive = job?.status === "queued" || job?.status === "running";
  const wasCanceled = job?.status === "failed" && job.error?.code === "job_canceled";

  return (
    <main id="main-content" className="page page--reading">
      <div className="page-header">
        <div>
          <h1 className="h1-page mono">{slug}</h1>
          <div style={{ display: "flex", alignItems: "center", gap: "12px", flexWrap: "wrap" }}>
            <StatusBadge status={job?.status === "failed" && repo.status !== "ready" ? "failed" : repo.status} />
            <span style={{ fontSize: "13px", color: "var(--text-muted)" }}>
              You can leave this page. Indexing continues in the background.
            </span>
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
          {isJobActive && job ? (
            <button
              type="button"
              className="btn btn--secondary"
              disabled={cancelMutation.isPending}
              onClick={() => cancelMutation.mutate(job.id)}
            >
              <StopIcon />
              <span>{cancelMutation.isPending ? "Stopping…" : "Stop indexing"}</span>
            </button>
          ) : null}

          {repo.status === "ready" ? (
            <Link to={`/repos/${repo.id}`} className="btn btn--primary">
              Ask a question
            </Link>
          ) : null}
        </div>
      </div>

      <div className="inline-alert inline-alert--neutral" aria-live="polite" style={{ marginBottom: "16px" }}>
        <span className="mono" style={{ fontSize: "13px" }}>
          {tickerText}
        </span>
      </div>

      {job?.status === "failed" ? (
        <div
          className={`inline-alert ${wasCanceled ? "inline-alert--warning" : "inline-alert--danger"}`}
          role="alert"
          style={{ marginBottom: "16px" }}
        >
          <div style={{ flex: 1 }}>
            <div style={{ fontWeight: 500 }}>
              {wasCanceled ? "Indexing stopped" : "Indexing failed"}
            </div>
            <div>{job.error?.message ?? "An error occurred while indexing this repository."}</div>
            <div style={{ marginTop: "8px", display: "flex", gap: "8px", flexWrap: "wrap" }}>
              {job.can_retry ? (
                <button
                  type="button"
                  className="btn btn--secondary btn--sm"
                  disabled={retryMutation.isPending}
                  onClick={() => retryMutation.mutate(job.id)}
                >
                  {retryMutation.isPending ? "Retrying…" : "Retry indexing"}
                </button>
              ) : null}
              <Link to={`/repos/${repo.id}/settings`} className="btn btn--ghost btn--sm">
                Repository settings
              </Link>
            </div>
          </div>
        </div>
      ) : null}

      {retryMutation.isError ? <ErrorBanner error={retryMutation.error} /> : null}
      {cancelMutation.isError ? <ErrorBanner error={cancelMutation.error} /> : null}

      <ProgressStages stages={stages} />

      {job && job.warnings.length > 0 ? (
        <details className="panel panel--compact" style={{ marginTop: "24px" }}>
          <summary style={{ cursor: "pointer", fontWeight: 500, fontSize: "14px" }}>
            Files using line-based fallback ({job.warnings.length})
          </summary>
          <ul
            style={{
              margin: "12px 0 0",
              paddingLeft: "20px",
              display: "grid",
              gap: "6px",
              fontSize: "13px",
            }}
          >
            {job.warnings.map((w, idx) => (
              <li key={`${w.path}-${idx}`}>
                <span className="mono">{w.path}</span> — {w.reason}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </main>
  );
}
