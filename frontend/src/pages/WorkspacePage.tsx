import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  ApiClientError,
  createConversation,
  fetchConversationDetail,
  fetchStarterQuestions,
  fetchUsage,
  formatApiErrorMessage,
  listConversations,
  openMessageStream,
  putFeedback,
  type FeedbackRating,
  type MessageSummary,
  type SourceType,
} from "../api/client";
import {
  CheckIcon,
  PanelLeftIcon,
  PlusIcon,
  SendIcon,
  StopIcon,
  ThumbDownIcon,
  ThumbUpIcon,
} from "../components/Icons";
import {
  MarkdownWithCitations,
  type SourceCitationItem,
} from "../components/MarkdownWithCitations";
import { SourceList } from "../components/SourceList";
import { SourceViewer } from "../components/SourceViewer";
import {
  EmptyState,
  ErrorBanner,
  LoadingSkeleton,
  QuotaIndicator,
  Spinner,
} from "../components/States";
import { useToast } from "../components/Toast";
import { useResolvedRepo } from "../hooks/useResolvedRepo";
import { useSession } from "../hooks/useSession";
import { formatCount, shortSha } from "../lib/format";
import { readAnswerStream } from "../lib/stream";
import { ErrorPage } from "./ErrorPage";

interface LiveStreamingTurn {
  question: string;
  phase: "retrieving" | "generating";
  content: string;
  citations: SourceCitationItem[];
  interrupted: boolean;
  errorMessage: string | null;
}

const SOURCE_CHIP_GROUPS: { key: string; label: string; types: SourceType[] }[] = [
  { key: "code", label: "Code", types: ["code"] },
  { key: "doc", label: "Docs", types: ["doc"] },
  { key: "commit", label: "Commits", types: ["commit"] },
  { key: "issue_pr", label: "Issues & PRs", types: ["issue", "pr"] },
];

function FeedbackControl({
  message,
  onSaved,
}: {
  message: MessageSummary;
  onSaved: () => void;
}) {
  const { showToast } = useToast();
  const [selected, setSelected] = useState<FeedbackRating | null>(
    message.my_feedback === "helpful" || message.my_feedback === "not_helpful"
      ? message.my_feedback
      : null,
  );
  const [commentOpen, setCommentOpen] = useState(false);
  const [comment, setComment] = useState("");
  const commentId = useId();

  useEffect(() => {
    setSelected(
      message.my_feedback === "helpful" || message.my_feedback === "not_helpful"
        ? message.my_feedback
        : null,
    );
  }, [message.my_feedback]);

  const mutation = useMutation({
    mutationFn: (params: { rating: FeedbackRating; commentText?: string | null }) =>
      putFeedback({
        messageId: message.id,
        rating: params.rating,
        comment: params.commentText ?? null,
      }),
    onSuccess: (res) => {
      if (res.rating === "helpful" || res.rating === "not_helpful") {
        setSelected(res.rating);
      }
      setCommentOpen(false);
      showToast("Feedback saved");
      onSaved();
    },
  });

  return (
    <div style={{ marginTop: "12px", display: "grid", gap: "8px" }}>
      <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
        <button
          type="button"
          className={`filter-chip ${selected === "helpful" ? "filter-chip--selected" : ""}`}
          aria-pressed={selected === "helpful"}
          disabled={mutation.isPending}
          onClick={() => {
            setCommentOpen(false);
            mutation.mutate({ rating: "helpful" });
          }}
        >
          <ThumbUpIcon />
          <span>Helpful</span>
        </button>
        <button
          type="button"
          className={`filter-chip ${selected === "not_helpful" ? "filter-chip--selected" : ""}`}
          aria-pressed={selected === "not_helpful"}
          disabled={mutation.isPending}
          onClick={() => {
            setCommentOpen(true);
            mutation.mutate({ rating: "not_helpful" });
          }}
        >
          <ThumbDownIcon />
          <span>Not helpful</span>
        </button>
      </div>

      {commentOpen ? (
        <div style={{ display: "flex", gap: "8px", alignItems: "center", maxWidth: "460px" }}>
          <label htmlFor={commentId} className="sr-only">
            Feedback comment (optional)
          </label>
          <input
            id={commentId}
            type="text"
            className="input"
            placeholder="What was missing or inaccurate? (optional)"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            maxLength={2000}
          />
          <button
            type="button"
            className="btn btn--secondary btn--sm"
            disabled={mutation.isPending}
            onClick={() => mutation.mutate({ rating: "not_helpful", commentText: comment })}
          >
            Save
          </button>
        </div>
      ) : null}
    </div>
  );
}

export function WorkspacePage({ isSample = false }: { isSample?: boolean }) {
  const resolved = useResolvedRepo(isSample);
  const { user, getLoginUrl } = useSession();
  const queryClient = useQueryClient();

  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [selectedSourceKeys, setSelectedSourceKeys] = useState<string[]>([]);
  const [pathFilterOpen, setPathFilterOpen] = useState(false);
  const [pathPrefix, setPathPrefix] = useState("");
  const [draft, setDraft] = useState("");
  const [liveTurn, setLiveTurn] = useState<LiveStreamingTurn | null>(null);
  const [failedQuestion, setFailedQuestion] = useState<string | null>(null);
  const [activeCitation, setActiveCitation] = useState<SourceCitationItem | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const autoSelectedRepoRef = useRef<string | null>(null);
  const lastTriggerRef = useRef<HTMLElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const scrollBottomRef = useRef<HTMLDivElement | null>(null);
  const composerId = useId();
  const pathInputId = useId();

  const repoId = resolved.repoId;

  const usageQuery = useQuery({
    queryKey: ["usage"],
    queryFn: ({ signal }) => fetchUsage(signal),
    retry: false,
    staleTime: 30_000,
  });

  const conversationsQuery = useQuery({
    queryKey: ["conversations", repoId],
    queryFn: ({ signal }) => listConversations(repoId!, { limit: 30 }, signal),
    enabled: Boolean(repoId && resolved.status === "ready"),
    retry: false,
  });

  const startersQuery = useQuery({
    queryKey: ["starter-questions", repoId],
    queryFn: ({ signal }) => fetchStarterQuestions(repoId!, signal),
    enabled: Boolean(repoId && resolved.status === "ready"),
    retry: false,
  });

  const detailQuery = useQuery({
    queryKey: ["conversation", activeConvId],
    queryFn: ({ signal }) => fetchConversationDetail(activeConvId!, signal),
    enabled: Boolean(activeConvId),
    retry: false,
  });

  // Select the most recent thread once when loading an existing repository.
  useEffect(() => {
    const firstThread = conversationsQuery.data?.items[0];
    if (
      repoId &&
      autoSelectedRepoRef.current !== repoId &&
      !activeConvId &&
      firstThread
    ) {
      autoSelectedRepoRef.current = repoId;
      setActiveConvId(firstThread.id);
    }
  }, [activeConvId, conversationsQuery.data, repoId]);

  useEffect(() => {
    autoSelectedRepoRef.current = null;
    setActiveConvId(null);
    setLiveTurn(null);
    setFailedQuestion(null);
    setActiveCitation(null);
  }, [repoId]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 130)}px`;
  }, [draft]);

  const openCitation = (citation: SourceCitationItem, triggerEl: HTMLElement | null) => {
    lastTriggerRef.current = triggerEl;
    setActiveCitation(citation);
    if (typeof window !== "undefined" && window.innerWidth < 1360) {
      setSidebarOpen(false);
    }
  };

  const buildFilters = () => {
    const sourceTypes: SourceType[] = [];
    for (const group of SOURCE_CHIP_GROUPS) {
      if (selectedSourceKeys.includes(group.key)) {
        sourceTypes.push(...group.types);
      }
    }
    const trimmedPath = pathPrefix.trim();
    if (sourceTypes.length === 0 && !trimmedPath) {
      return null;
    }
    return {
      source_types: sourceTypes.length > 0 ? sourceTypes : null,
      path_prefix: trimmedPath || null,
    };
  };

  const submitQuestion = async (rawQuestion: string) => {
    const questionText = rawQuestion.trim();
    if (!questionText || !repoId || liveTurn) return;

    setFailedQuestion(null);
    setDraft("");

    let targetConvId = activeConvId;
    if (!targetConvId) {
      try {
        const created = await createConversation(repoId);
        targetConvId = created.id;
        setActiveConvId(created.id);
        await queryClient.invalidateQueries({ queryKey: ["conversations", repoId] });
      } catch (err) {
        const msg =
          err instanceof ApiClientError
            ? formatApiErrorMessage(err)
            : "Unable to start conversation.";
        setFailedQuestion(questionText);
        setLiveTurn({
          question: questionText,
          phase: "retrieving",
          content: "",
          citations: [],
          interrupted: false,
          errorMessage: msg,
        });
        return;
      }
    }

    const controller = new AbortController();
    abortRef.current = controller;

    setLiveTurn({
      question: questionText,
      phase: "retrieving",
      content: "",
      citations: [],
      interrupted: false,
      errorMessage: null,
    });

    try {
      const stream = await openMessageStream({
        conversationId: targetConvId,
        content: questionText,
        filters: buildFilters(),
        signal: controller.signal,
      });

      for await (const event of readAnswerStream(stream, controller.signal)) {
        if (event.type === "status") {
          setLiveTurn((prev) => (prev ? { ...prev, phase: event.data.phase } : prev));
        } else if (event.type === "sources") {
          setLiveTurn((prev) =>
            prev ? { ...prev, citations: event.data.items } : prev,
          );
        } else if (event.type === "token") {
          setLiveTurn((prev) =>
            prev ? { ...prev, content: prev.content + event.data.text } : prev,
          );
        } else if (event.type === "error") {
          setFailedQuestion(questionText);
          setLiveTurn((prev) =>
            prev
              ? { ...prev, errorMessage: event.data.message || "The answer service didn't respond. Try again." }
              : prev,
          );
        } else if (event.type === "done") {
          await queryClient.invalidateQueries({ queryKey: ["conversation", targetConvId] });
          await queryClient.invalidateQueries({ queryKey: ["conversations", repoId] });
          await queryClient.invalidateQueries({ queryKey: ["usage"] });
          setLiveTurn(null);
          return;
        }
      }
    } catch (err) {
      if (controller.signal.aborted) {
        setLiveTurn((prev) => (prev ? { ...prev, interrupted: true } : prev));
        await queryClient.invalidateQueries({ queryKey: ["conversation", targetConvId] });
        return;
      }
      const msg =
        err instanceof ApiClientError
          ? formatApiErrorMessage(err)
          : "The answer service didn't respond. Try again.";
      setFailedQuestion(questionText);
      setLiveTurn((prev) => (prev ? { ...prev, errorMessage: msg } : prev));
    } finally {
      abortRef.current = null;
      scrollBottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
    }
  };

  const handleStopStream = () => {
    abortRef.current?.abort();
  };

  const handleComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitQuestion(draft);
    }
  };

  if (resolved.isLoading) {
    return (
      <main id="main-content" className="page page--reading">
        <LoadingSkeleton lines={5} label="Loading repository workspace" />
      </main>
    );
  }

  if (resolved.isError) {
    if (isSample) {
      return (
        <main id="main-content" className="page page--form">
          <EmptyState
            title="Sample repository not available yet."
            description="No public sample repository has been seeded on this server. Sign in with GitHub to index your own repository."
            actions={
              <a href={getLoginUrl("/repos")} className="btn btn--primary">
                Sign in with GitHub
              </a>
            }
          />
        </main>
      );
    }
    return <ErrorPage kind="not_found" error={resolved.error} />;
  }

  if (!repoId) {
    return <ErrorPage kind="not_found" />;
  }

  if (resolved.status !== "ready") {
    return (
      <main id="main-content" className="page page--reading">
        <EmptyState
          title="Repository indexing in progress."
          description={`${resolved.slug} is currently ${resolved.status ?? "queued"}. View live indexing stages before asking questions.`}
          actions={
            <Link to={`/repos/${repoId}/indexing`} className="btn btn--primary">
              View indexing progress
            </Link>
          }
        />
      </main>
    );
  }

  const messages = detailQuery.data?.messages ?? [];
  const threads = conversationsQuery.data?.items ?? [];
  const starters = startersQuery.data?.items ?? [];
  const questionQuota = usageQuery.data?.limits.question;
  const isStreaming = Boolean(liveTurn && !liveTurn.interrupted && !liveTurn.errorMessage);
  const allSelected = selectedSourceKeys.length === 0;

  return (
    <div className="workspace-shell">
      {sidebarOpen ? (
        <aside className="workspace-sidebar" aria-label="Conversation threads">
          <button
            type="button"
            className="btn btn--secondary"
            style={{ width: "100%", justifyContent: "flex-start" }}
            disabled={isStreaming}
            onClick={() => {
              autoSelectedRepoRef.current = repoId;
              setActiveConvId(null);
              setLiveTurn(null);
              setFailedQuestion(null);
              setActiveCitation(null);
              textareaRef.current?.focus();
            }}
          >
            <PlusIcon />
            <span>New thread</span>
          </button>

          <div className="thread-list">
            {conversationsQuery.isLoading ? (
              <LoadingSkeleton lines={3} label="Loading threads" />
            ) : threads.length === 0 ? (
              <div style={{ fontSize: "12px", color: "var(--text-muted)", padding: "8px" }}>
                No threads yet.
              </div>
            ) : (
              threads.map((thread) => (
                <button
                  key={thread.id}
                  type="button"
                  className={`thread-item ${activeConvId === thread.id ? "thread-item--active" : ""}`}
                  onClick={() => {
                    setActiveConvId(thread.id);
                    setLiveTurn(null);
                    setFailedQuestion(null);
                  }}
                  title={thread.preview ?? "New thread"}
                >
                  {thread.preview || "New conversation"}
                </button>
              ))
            )}
          </div>
        </aside>
      ) : null}

      <div className="workspace-main">
        <div className="workspace-strip">
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              onClick={() => setSidebarOpen((prev) => !prev)}
              aria-expanded={sidebarOpen}
            >
              <PanelLeftIcon />
              <span>Threads</span>
            </button>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: "12px" }} className="tabular-nums">
            {resolved.indexedSha ? (
              <span className="mono" title={resolved.indexedSha}>
                {shortSha(resolved.indexedSha)}
              </span>
            ) : null}
            {resolved.chunksCount !== null ? (
              <span>{formatCount(resolved.chunksCount)} chunks</span>
            ) : null}
          </div>
        </div>

        <main id="main-content" className="workspace-scroll">
          <div className="workspace-column">
            {detailQuery.isLoading && activeConvId ? (
              <LoadingSkeleton lines={4} label="Loading conversation" />
            ) : detailQuery.isError ? (
              <ErrorBanner
                error={detailQuery.error}
                onRetry={() => void detailQuery.refetch()}
              />
            ) : messages.length === 0 && !liveTurn ? (
              <section style={{ paddingTop: "16px" }}>
                <h1 className="h1-page">Ask a question about {resolved.slug}</h1>
                <p style={{ margin: "0 0 16px", color: "var(--text-muted)" }}>
                  Every answer searches AST code units and documentation pinned to the indexed
                  commit and cites exact file paths and line ranges.
                </p>

                {starters.length > 0 ? (
                  <div style={{ display: "grid", gap: "8px" }}>
                    {starters.slice(0, 3).map((starter, idx) => (
                      <button
                        key={idx}
                        type="button"
                        className="btn btn--secondary"
                        style={{ justifyContent: "flex-start", textAlign: "left", height: "auto", padding: "8px 12px", whiteSpace: "normal" }}
                        onClick={() => void submitQuestion(starter)}
                      >
                        {starter}
                      </button>
                    ))}
                  </div>
                ) : null}
              </section>
            ) : (
              <>
                {messages.map((msg) =>
                  msg.role === "user" ? (
                    <div key={msg.id}>
                      <h2 className="turn-question">{msg.content}</h2>
                    </div>
                  ) : (
                    <article key={msg.id} className="turn-answer">
                      <MarkdownWithCitations
                        markdown={msg.content}
                        citations={msg.citations}
                        onSelectCitation={openCitation}
                      />

                      {msg.status === "incomplete" ? (
                        <div
                          className="inline-alert inline-alert--neutral"
                          style={{ marginTop: "12px" }}
                        >
                          Answer interrupted or incomplete.
                        </div>
                      ) : null}

                      {msg.partially_unsupported ? (
                        <div
                          className="inline-alert inline-alert--warning"
                          style={{ marginTop: "12px" }}
                        >
                          Some parts of this answer lacked a verifiable source in the retrieved context.
                        </div>
                      ) : null}

                      <SourceList citations={msg.citations} onSelect={openCitation} />

                      {user ? (
                        <FeedbackControl
                          message={msg}
                          onSaved={() =>
                            void queryClient.invalidateQueries({
                              queryKey: ["conversation", activeConvId],
                            })
                          }
                        />
                      ) : null}
                    </article>
                  ),
                )}

                {liveTurn ? (
                  <article className="turn-answer" aria-live="polite">
                    <h2 className="turn-question">{liveTurn.question}</h2>

                    {liveTurn.errorMessage ? (
                      <div className="inline-alert inline-alert--danger" role="alert">
                        <div style={{ flex: 1 }}>
                          <div>{liveTurn.errorMessage}</div>
                          {failedQuestion ? (
                            <div style={{ marginTop: "8px" }}>
                              <button
                                type="button"
                                className="btn btn--secondary btn--sm"
                                onClick={() => {
                                  const retryText = failedQuestion;
                                  setLiveTurn(null);
                                  void submitQuestion(retryText);
                                }}
                              >
                                Try again
                              </button>
                            </div>
                          ) : null}
                        </div>
                      </div>
                    ) : (
                      <>
                        {!liveTurn.content && !liveTurn.interrupted ? (
                          <div
                            style={{
                              display: "inline-flex",
                              alignItems: "center",
                              gap: "8px",
                              color: "var(--text-muted)",
                              fontSize: "14px",
                            }}
                          >
                            <Spinner />
                            <span>
                              {liveTurn.phase === "generating"
                                ? "Writing answer with sources…"
                                : "Searching AST index…"}
                            </span>
                          </div>
                        ) : null}

                        {liveTurn.content ? (
                          <MarkdownWithCitations
                            markdown={liveTurn.content}
                            citations={liveTurn.citations}
                            onSelectCitation={openCitation}
                          />
                        ) : null}

                        {liveTurn.interrupted ? (
                          <div
                            className="inline-alert inline-alert--neutral"
                            style={{ marginTop: "12px" }}
                          >
                            Answer interrupted.
                          </div>
                        ) : null}

                        {liveTurn.citations.length > 0 ? (
                          <SourceList citations={liveTurn.citations} onSelect={openCitation} />
                        ) : null}
                      </>
                    )}
                  </article>
                ) : null}
              </>
            )}
            <div ref={scrollBottomRef} />
          </div>
        </main>

        <div className="composer-dock">
          <form
            className="composer-inner"
            onSubmit={(e) => {
              e.preventDefault();
              void submitQuestion(draft);
            }}
          >
            <div className="composer-toolbar">
              <div className="chip-row" role="group" aria-label="Filter source types">
                <button
                  type="button"
                  className={`filter-chip ${allSelected ? "filter-chip--selected" : ""}`}
                  aria-pressed={allSelected}
                  onClick={() => setSelectedSourceKeys([])}
                >
                  {allSelected ? <CheckIcon /> : null}
                  <span>All</span>
                </button>
                {SOURCE_CHIP_GROUPS.map((group) => {
                  const active = selectedSourceKeys.includes(group.key);
                  return (
                    <button
                      key={group.key}
                      type="button"
                      className={`filter-chip ${active ? "filter-chip--selected" : ""}`}
                      aria-pressed={active}
                      onClick={() =>
                        setSelectedSourceKeys((prev) =>
                          prev.includes(group.key)
                            ? prev.filter((k) => k !== group.key)
                            : [...prev, group.key],
                        )
                      }
                    >
                      {group.label}
                    </button>
                  );
                })}
              </div>

              <button
                type="button"
                className={`filter-chip ${pathFilterOpen || pathPrefix ? "filter-chip--selected" : ""}`}
                onClick={() => setPathFilterOpen((prev) => !prev)}
                aria-expanded={pathFilterOpen}
              >
                Filter path
              </button>
            </div>

            {pathFilterOpen ? (
              <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                <label htmlFor={pathInputId} className="sr-only">
                  Path prefix filter
                </label>
                <input
                  id={pathInputId}
                  type="text"
                  className="input input--mono"
                  placeholder="src/itsdangerous/"
                  value={pathPrefix}
                  onChange={(e) => setPathPrefix(e.target.value)}
                  maxLength={300}
                />
                {pathPrefix ? (
                  <button
                    type="button"
                    className="btn btn--ghost btn--sm"
                    onClick={() => setPathPrefix("")}
                  >
                    Clear
                  </button>
                ) : null}
              </div>
            ) : null}

            <div className="composer-input-row">
              <label htmlFor={composerId} className="sr-only">
                Ask a question about {resolved.slug}
              </label>
              <textarea
                ref={textareaRef}
                id={composerId}
                rows={1}
                className="textarea"
                placeholder={`Ask how ${resolved.slug} works…`}
                value={draft}
                maxLength={2000}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={handleComposerKeyDown}
              />
              {isStreaming ? (
                <button
                  type="button"
                  className="btn btn--secondary"
                  onClick={handleStopStream}
                >
                  <StopIcon />
                  <span>Stop</span>
                </button>
              ) : (
                <button
                  type="submit"
                  className="btn btn--primary"
                  disabled={!draft.trim()}
                >
                  <SendIcon />
                  <span>Send</span>
                </button>
              )}
            </div>

            <div className="composer-footer">
              <div>
                {questionQuota ? (
                  <QuotaIndicator
                    remaining={questionQuota.remaining}
                    resetsAt={usageQuery.data?.resets_at}
                  />
                ) : null}
              </div>
              <div style={{ display: "inline-flex", alignItems: "center", gap: "12px" }}>
                {draft.length >= 1800 ? (
                  <span className="tabular-nums">{draft.length} / 2,000</span>
                ) : null}
                <span>Enter to send · Shift+Enter for new line</span>
              </div>
            </div>
          </form>
        </div>
      </div>

      {activeCitation ? (
        <SourceViewer
          citation={activeCitation}
          repoSha={resolved.indexedSha}
          variant="workspace"
          onClose={() => {
            setActiveCitation(null);
            lastTriggerRef.current?.focus();
          }}
        />
      ) : null}
    </div>
  );
}
