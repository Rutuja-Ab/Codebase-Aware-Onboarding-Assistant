import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  createGuide,
  downloadGuideMarkdown,
  fetchGuideDetail,
  fetchJob,
  listGuides,
} from "../api/client";
import { DownloadIcon, RefreshIcon } from "../components/Icons";
import {
  MarkdownWithCitations,
  type SourceCitationItem,
} from "../components/MarkdownWithCitations";
import { SourceViewer } from "../components/SourceViewer";
import { EmptyState, ErrorBanner, LoadingSkeleton } from "../components/States";
import { useToast } from "../components/Toast";
import { useResolvedRepo } from "../hooks/useResolvedRepo";
import { useSession } from "../hooks/useSession";
import { shortSha } from "../lib/format";
import { ErrorPage } from "./ErrorPage";

interface TocItem {
  id: string;
  title: string;
}

function extractHeadings(markdown: string): TocItem[] {
  const headings: TocItem[] = [];
  for (const line of markdown.split(/\r?\n/)) {
    const match = /^##\s+(.+)$/.exec(line.trim());
    if (match && match[1]) {
      const title = match[1].trim();
      const id = title
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-|-$/g, "");
      headings.push({ id, title });
    }
  }
  return headings;
}

export function GuidePage({ isSample = false }: { isSample?: boolean }) {
  const resolved = useResolvedRepo(isSample);
  const { user, getLoginUrl } = useSession();
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [selectedGuideId, setSelectedGuideId] = useState<string | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [activeCitation, setActiveCitation] = useState<SourceCitationItem | null>(null);
  const lastTriggerRef = useRef<HTMLElement | null>(null);
  const versionSelectId = useId();

  const repoId = resolved.repoId;
  const isReadOnlySample = resolved.isSampleMode || !resolved.canMutate;

  const guidesQuery = useQuery({
    queryKey: ["guides", repoId],
    queryFn: ({ signal }) => listGuides(repoId!, signal),
    enabled: Boolean(repoId && !isReadOnlySample),
    retry: false,
  });

  const jobQuery = useQuery({
    queryKey: ["job", activeJobId],
    queryFn: ({ signal }) => fetchJob(activeJobId!, signal),
    enabled: Boolean(activeJobId),
    refetchInterval: (query) => {
      const status = query.state.data?.job.status;
      return status === "queued" || status === "running" ? 2000 : false;
    },
  });

  useEffect(() => {
    const status = jobQuery.data?.job.status;
    if (status === "succeeded") {
      setActiveJobId(null);
      void queryClient.invalidateQueries({ queryKey: ["guides", repoId] });
      void queryClient.invalidateQueries({ queryKey: ["usage"] });
    }
  }, [jobQuery.data?.job.status, queryClient, repoId]);

  const versions = guidesQuery.data?.items ?? [];
  const effectiveGuideId = selectedGuideId ?? versions[0]?.id ?? null;

  const guideDetailQuery = useQuery({
    queryKey: ["guide", effectiveGuideId],
    queryFn: ({ signal }) => fetchGuideDetail(effectiveGuideId!, signal),
    enabled: Boolean(effectiveGuideId && !isReadOnlySample),
  });

  const generateMutation = useMutation({
    mutationFn: () => createGuide(repoId!),
    onSuccess: (created) => {
      setActiveJobId(created.job.id);
      setSelectedGuideId(null);
      void queryClient.invalidateQueries({ queryKey: ["usage"] });
    },
  });

  const tocItems = useMemo(
    () => extractHeadings(guideDetailQuery.data?.content_md ?? ""),
    [guideDetailQuery.data?.content_md],
  );

  const handleDownload = async () => {
    if (!effectiveGuideId) return;
    try {
      const { filename, content } = await downloadGuideMarkdown(effectiveGuideId);
      const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      showToast("Guide downloaded as Markdown");
    } catch {
      showToast("Unable to download guide");
    }
  };

  if (resolved.isLoading) {
    return (
      <main id="main-content" className="page page--reading">
        <LoadingSkeleton lines={5} label="Loading onboarding guide" />
      </main>
    );
  }

  if (resolved.isError) {
    return <ErrorPage kind="not_found" error={resolved.error} />;
  }

  if (isReadOnlySample) {
    return (
      <main id="main-content" className="page page--reading">
        <div className="page-header">
          <div>
            <h1 className="h1-page">Architecture & Onboarding Guide</h1>
            <p style={{ margin: 0, color: "var(--text-muted)" }}>
              Structured codebase guide with per-section citations for <span className="mono">{resolved.slug}</span>.
            </p>
          </div>
          {!user ? (
            <a href={getLoginUrl("/repos")} className="btn btn--primary">
              Sign in with GitHub
            </a>
          ) : (
            <Link to="/repos" className="btn btn--primary">
              Go to your repositories
            </Link>
          )}
        </div>

        <EmptyState
          title="Guide generation requires signing in."
          description="In read-only sample mode you can ask questions and inspect AST vs fallback files. Sign in with GitHub to generate and download multi-section guides on your own repositories."
          actions={
            !user ? (
              <a href={getLoginUrl("/repos")} className="btn btn--primary">
                Sign in with GitHub
              </a>
            ) : (
              <Link to="/repos/new" className="btn btn--primary">
                Add repository
              </Link>
            )
          }
        />
      </main>
    );
  }

  const isGenerating =
    generateMutation.isPending ||
    jobQuery.data?.job.status === "queued" ||
    jobQuery.data?.job.status === "running";

  return (
    <div style={{ display: "flex", minHeight: "calc(100vh - var(--header-height))" }}>
      <main id="main-content" className="page" style={{ flex: 1 }}>
        <div className="page-header">
          <div>
            <h1 className="h1-page">Architecture & Onboarding Guide</h1>
            <div style={{ display: "flex", alignItems: "center", gap: "12px", flexWrap: "wrap" }}>
              {versions.length > 0 ? (
                <div style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
                  <label htmlFor={versionSelectId} className="sr-only">
                    Guide version
                  </label>
                  <select
                    id={versionSelectId}
                    className="select mono"
                    style={{ width: "auto" }}
                    value={effectiveGuideId ?? ""}
                    onChange={(e) => setSelectedGuideId(e.target.value)}
                  >
                    {versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        v{v.version} · {shortSha(v.indexed_sha)}
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
            {effectiveGuideId ? (
              <button type="button" className="btn btn--secondary" onClick={() => void handleDownload()}>
                <DownloadIcon />
                <span>Download .md</span>
              </button>
            ) : null}
            <button
              type="button"
              className="btn btn--primary"
              disabled={isGenerating || resolved.status !== "ready"}
              onClick={() => generateMutation.mutate()}
            >
              <RefreshIcon />
              <span>{isGenerating ? "Generating…" : versions.length > 0 ? "Regenerate" : "Generate guide"}</span>
            </button>
          </div>
        </div>

        {generateMutation.isError ? (
          <div style={{ marginBottom: "16px" }}>
            <ErrorBanner error={generateMutation.error} />
          </div>
        ) : null}

        {isGenerating && jobQuery.data?.job ? (
          <div className="inline-alert inline-alert--neutral" style={{ marginBottom: "16px" }}>
            Generating guide sections ({jobQuery.data.job.progress.done} of{" "}
            {jobQuery.data.job.progress.total ?? 6})…
          </div>
        ) : null}

        {jobQuery.data?.job.status === "failed" ? (
          <div className="inline-alert inline-alert--danger" role="alert" style={{ marginBottom: "16px" }}>
            {jobQuery.data.job.error?.message ?? "Guide generation failed."}
          </div>
        ) : null}

        {guidesQuery.isLoading ? (
          <div className="panel">
            <LoadingSkeleton lines={6} label="Loading guides" />
          </div>
        ) : guidesQuery.isError ? (
          <ErrorBanner error={guidesQuery.error} onRetry={() => void guidesQuery.refetch()} />
        ) : versions.length === 0 ? (
          <EmptyState
            title="No onboarding guide yet."
            description="Generate a structured guide covering architecture, entry points, and local setup with sources."
            actions={
              <button
                type="button"
                className="btn btn--primary"
                disabled={isGenerating || resolved.status !== "ready"}
                onClick={() => generateMutation.mutate()}
              >
                {isGenerating ? "Generating…" : "Generate guide"}
              </button>
            }
          />
        ) : guideDetailQuery.isLoading ? (
          <div className="panel">
            <LoadingSkeleton lines={8} label="Loading guide content" />
          </div>
        ) : guideDetailQuery.isError ? (
          <ErrorBanner error={guideDetailQuery.error} onRetry={() => void guideDetailQuery.refetch()} />
        ) : guideDetailQuery.data ? (
          <div className="guide-layout">
            <aside className="guide-toc" aria-label="Guide sections">
              <div style={{ fontSize: "12px", fontWeight: 600, color: "var(--text-muted)" }}>
                Contents
              </div>
              {tocItems.map((item, idx) => (
                <a key={`${item.id}-${idx}`} href={`#${item.id}`}>
                  {item.title}
                </a>
              ))}
            </aside>

            <article className="panel" style={{ minWidth: 0 }}>
              <MarkdownWithCitations
                markdown={guideDetailQuery.data.content_md}
                citations={guideDetailQuery.data.citations}
                onSelectCitation={(citation, triggerEl) => {
                  lastTriggerRef.current = triggerEl;
                  setActiveCitation(citation);
                }}
              />
            </article>
          </div>
        ) : null}
      </main>

      {activeCitation ? (
        <SourceViewer
          citation={activeCitation}
          repoSha={guideDetailQuery.data?.indexed_sha ?? resolved.indexedSha}
          variant="drawer"
          onClose={() => {
            setActiveCitation(null);
            lastTriggerRef.current?.focus();
          }}
        />
      ) : null}
    </div>
  );
}
