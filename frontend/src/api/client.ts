import type { components } from "./schema";

export type ApiErrorCode =
  | "invalid_request"
  | "unauthenticated"
  | "csrf_failed"
  | "not_found"
  | "repo_not_ready"
  | "repo_reindex_required"
  | "job_in_progress"
  | "conversation_busy"
  | "repo_already_added"
  | "repo_limit_reached"
  | "job_not_retryable"
  | "job_not_cancelable"
  | "payload_too_large"
  | "validation_error"
  | "repo_url_invalid"
  | "repo_not_found_on_github"
  | "repo_not_public"
  | "repo_too_large"
  | "quota_exceeded"
  | "reindex_cooldown"
  | "rate_limited"
  | "llm_unavailable"
  | "embedding_unavailable"
  | "github_unavailable"
  | "service_unavailable"
  | "github_rate_limited"
  | "upstream_timeout"
  | "internal_error";

export type MeResponse = components["schemas"]["MeResponse"];
export type UserSummary = components["schemas"]["UserSummary"];
export type UsageResponse = components["schemas"]["UsageResponse"];
export type SampleRepoResponse = components["schemas"]["SampleRepoResponse"];
export type RepositorySummary = components["schemas"]["RepositorySummary"];
export type RepoListResponse = components["schemas"]["RepoListResponse"];
export type CreateRepoResponse = components["schemas"]["CreateRepoResponse"];
export type JobSummary = components["schemas"]["JobSummary"];
export type JobResponse = components["schemas"]["JobResponse"];
export type StarterQuestionsResponse = components["schemas"]["StarterQuestionsResponse"];
export type ConversationSummary = components["schemas"]["ConversationSummary"];
export type ConversationListResponse = components["schemas"]["ConversationListResponse"];
export type ConversationDetailResponse = components["schemas"]["ConversationDetailResponse"];
export type MessageSummary = components["schemas"]["MessageSummary"];
export type CitationSummary = components["schemas"]["CitationSummary"];
export type CitationDetail = components["schemas"]["CitationDetail"];
export type MessageFilters = components["schemas"]["MessageFilters"];
export type FeedbackRating = components["schemas"]["FeedbackRating"];
export type FeedbackResponse = components["schemas"]["FeedbackResponse"];
export type GuideSummary = components["schemas"]["GuideSummary"];
export type GuideListResponse = components["schemas"]["GuideListResponse"];
export type GuideDetailResponse = components["schemas"]["GuideDetailResponse"];
export type CreateGuideResponse = components["schemas"]["CreateGuideResponse"];
export type FileSummary = components["schemas"]["FileSummary"];
export type RepoFilesResponse = components["schemas"]["RepoFilesResponse"];
export type InspectorChunk = components["schemas"]["InspectorChunk"];
export type FileChunksResponse = components["schemas"]["FileChunksResponse"];
export type SourceType = components["schemas"]["SourceType"];

interface RawErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    details?: Record<string, unknown>;
    retry_after?: number;
    request_id?: string;
  };
}

const KNOWN_ERROR_CODES = new Set<string>([
  "invalid_request",
  "unauthenticated",
  "csrf_failed",
  "not_found",
  "repo_not_ready",
  "repo_reindex_required",
  "job_in_progress",
  "conversation_busy",
  "repo_already_added",
  "repo_limit_reached",
  "job_not_retryable",
  "job_not_cancelable",
  "payload_too_large",
  "validation_error",
  "repo_url_invalid",
  "repo_not_found_on_github",
  "repo_not_public",
  "repo_too_large",
  "quota_exceeded",
  "reindex_cooldown",
  "rate_limited",
  "llm_unavailable",
  "embedding_unavailable",
  "github_unavailable",
  "service_unavailable",
  "github_rate_limited",
  "upstream_timeout",
  "internal_error",
]);

const RETRYABLE_ERROR_CODES = new Set<ApiErrorCode>([
  "repo_not_ready",
  "job_in_progress",
  "conversation_busy",
  "quota_exceeded",
  "reindex_cooldown",
  "rate_limited",
  "llm_unavailable",
  "embedding_unavailable",
  "github_unavailable",
  "service_unavailable",
  "github_rate_limited",
  "upstream_timeout",
]);

export function normalizeErrorCode(rawCode: string | undefined, httpStatus: number): ApiErrorCode {
  if (rawCode && KNOWN_ERROR_CODES.has(rawCode)) {
    return rawCode as ApiErrorCode;
  }
  if (httpStatus === 401) return "unauthenticated";
  if (httpStatus === 403) return "csrf_failed";
  if (httpStatus === 404) return "not_found";
  if (httpStatus === 413) return "payload_too_large";
  if (httpStatus === 422) return "validation_error";
  if (httpStatus === 429) return "rate_limited";
  if (httpStatus === 503) return "service_unavailable";
  if (httpStatus === 504) return "upstream_timeout";
  if (httpStatus === 502) return "llm_unavailable";
  return "internal_error";
}

export class ApiClientError extends Error {
  readonly httpStatus: number;
  readonly code: ApiErrorCode;
  readonly details: Record<string, unknown> | null;
  readonly retryAfter: number | null;
  readonly requestId: string | null;
  readonly retryable: boolean;

  constructor(params: {
    httpStatus: number;
    code: ApiErrorCode;
    message: string;
    details?: Record<string, unknown> | null;
    retryAfter?: number | null;
    requestId?: string | null;
  }) {
    super(params.message);
    this.name = "ApiClientError";
    this.httpStatus = params.httpStatus;
    this.code = params.code;
    this.details = params.details ?? null;
    this.retryAfter = params.retryAfter ?? null;
    this.requestId = params.requestId ?? null;
    this.retryable = RETRYABLE_ERROR_CODES.has(params.code);
  }
}

export function formatApiErrorMessage(err: ApiClientError): string {
  switch (err.code) {
    case "quota_exceeded": {
      const limitName = typeof err.details?.limit === "string" ? err.details.limit : "daily";
      const resetsAt = typeof err.details?.resets_at === "string" ? err.details.resets_at : null;
      if (limitName === "global_question") {
        return resetsAt
          ? `Demo daily limit reached (resets at ${resetsAt}). Watch the walkthrough video in the repository README or check back after reset.`
          : "Demo daily limit reached. Watch the walkthrough video in the repository README or try again tomorrow.";
      }
      return resetsAt
        ? `Daily ${limitName} limit reached. Resets at ${resetsAt}.`
        : `Daily ${limitName} limit reached.`;
    }
    case "reindex_cooldown":
    case "rate_limited":
    case "github_rate_limited":
      return err.retryAfter !== null
        ? `${err.message} Retry in ${err.retryAfter}s.`
        : err.message;
    case "not_found":
      return "Resource not found.";
    case "unauthenticated":
      return "Please sign in with GitHub to continue.";
    case "repo_too_large": {
      const limitMb = err.details?.limit_mb;
      const sizeMb = err.details?.size_mb;
      if (typeof limitMb === "number" && typeof sizeMb === "number") {
        return `Repository size (${sizeMb} MB) exceeds the ${limitMb} MB cap.`;
      }
      return err.message;
    }
    default:
      return err.message;
  }
}

export async function parseErrorResponse(response: Response): Promise<ApiClientError> {
  let payload: RawErrorEnvelope | null = null;
  try {
    payload = (await response.json()) as RawErrorEnvelope;
  } catch {
    payload = null;
  }

  const body = payload?.error;
  const code = normalizeErrorCode(body?.code, response.status);
  const message =
    typeof body?.message === "string" && body.message.trim()
      ? body.message
      : `Request failed (HTTP ${response.status}).`;

  const retryHeader = response.headers.get("Retry-After");
  const parsedRetryHeader = retryHeader ? Number.parseInt(retryHeader, 10) : NaN;
  const retryAfter =
    typeof body?.retry_after === "number"
      ? body.retry_after
      : Number.isFinite(parsedRetryHeader)
        ? parsedRetryHeader
        : null;

  return new ApiClientError({
    httpStatus: response.status,
    code,
    message,
    details: body?.details ?? null,
    retryAfter,
    requestId: body?.request_id ?? response.headers.get("X-Request-ID"),
  });
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export async function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(options.headers ?? {}),
  };

  if (MUTATING_METHODS.has(method)) {
    headers["X-Requested-By"] = "web-app";
  }

  let bodyInit: BodyInit | undefined;
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    bodyInit = JSON.stringify(options.body);
  }

  let response: Response;
  try {
    response = await fetch(path, {
      method,
      credentials: "same-origin",
      headers,
      body: bodyInit,
      signal: options.signal,
    });
  } catch (err) {
    throw new ApiClientError({
      httpStatus: 503,
      code: "service_unavailable",
      message: err instanceof Error ? err.message : "Network error reaching server.",
    });
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

/** Sanitize a relative return_to path for /api/v1/auth/github/login (API §6.1). */
export function buildGithubLoginUrl(returnTo?: string): string {
  if (!returnTo || !returnTo.startsWith("/") || returnTo.startsWith("//")) {
    return "/api/v1/auth/github/login";
  }
  const params = new URLSearchParams({ return_to: returnTo });
  return `/api/v1/auth/github/login?${params.toString()}`;
}

export function fetchMe(signal?: AbortSignal): Promise<MeResponse> {
  return apiRequest<MeResponse>("/api/v1/me", { signal });
}

export function logout(): Promise<void> {
  return apiRequest<void>("/api/v1/auth/logout", { method: "POST" });
}

export function fetchUsage(signal?: AbortSignal): Promise<UsageResponse> {
  return apiRequest<UsageResponse>("/api/v1/usage", { signal });
}

export function fetchSampleRepo(signal?: AbortSignal): Promise<SampleRepoResponse> {
  return apiRequest<SampleRepoResponse>("/api/v1/sample", { signal });
}

export function listRepos(
  params: { limit?: number; cursor?: string | null } = {},
  signal?: AbortSignal,
): Promise<RepoListResponse> {
  const query = new URLSearchParams();
  if (params.limit !== undefined) query.set("limit", String(params.limit));
  if (params.cursor) query.set("cursor", params.cursor);
  const qs = query.toString();
  return apiRequest<RepoListResponse>(`/api/v1/repos${qs ? `?${qs}` : ""}`, { signal });
}

export function createRepo(url: string): Promise<CreateRepoResponse> {
  return apiRequest<CreateRepoResponse>("/api/v1/repos", {
    method: "POST",
    body: { url },
  });
}

export function fetchRepoDetail(repoId: string, signal?: AbortSignal): Promise<RepositorySummary> {
  return apiRequest<RepositorySummary>(`/api/v1/repos/${encodeURIComponent(repoId)}`, { signal });
}

export function deleteRepo(repoId: string): Promise<void> {
  return apiRequest<void>(`/api/v1/repos/${encodeURIComponent(repoId)}`, { method: "DELETE" });
}

export function triggerReindex(repoId: string): Promise<JobResponse> {
  return apiRequest<JobResponse>(`/api/v1/repos/${encodeURIComponent(repoId)}/reindex`, {
    method: "POST",
  });
}

export function fetchJob(jobId: string, signal?: AbortSignal): Promise<JobResponse> {
  return apiRequest<JobResponse>(`/api/v1/jobs/${encodeURIComponent(jobId)}`, { signal });
}

export function retryJob(jobId: string): Promise<JobResponse> {
  return apiRequest<JobResponse>(`/api/v1/jobs/${encodeURIComponent(jobId)}/retry`, {
    method: "POST",
  });
}

export function cancelJob(jobId: string): Promise<JobResponse> {
  return apiRequest<JobResponse>(`/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST",
  });
}

export function fetchStarterQuestions(
  repoId: string,
  signal?: AbortSignal,
): Promise<StarterQuestionsResponse> {
  return apiRequest<StarterQuestionsResponse>(
    `/api/v1/repos/${encodeURIComponent(repoId)}/starter-questions`,
    { signal },
  );
}

export function listConversations(
  repoId: string,
  params: { limit?: number; cursor?: string | null } = {},
  signal?: AbortSignal,
): Promise<ConversationListResponse> {
  const query = new URLSearchParams();
  if (params.limit !== undefined) query.set("limit", String(params.limit));
  if (params.cursor) query.set("cursor", params.cursor);
  const qs = query.toString();
  return apiRequest<ConversationListResponse>(
    `/api/v1/repos/${encodeURIComponent(repoId)}/conversations${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export function createConversation(repoId: string): Promise<ConversationSummary> {
  return apiRequest<ConversationSummary>(
    `/api/v1/repos/${encodeURIComponent(repoId)}/conversations`,
    { method: "POST" },
  );
}

export function fetchConversationDetail(
  conversationId: string,
  signal?: AbortSignal,
): Promise<ConversationDetailResponse> {
  return apiRequest<ConversationDetailResponse>(
    `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
    { signal },
  );
}

export async function openMessageStream(params: {
  conversationId: string;
  content: string;
  filters?: MessageFilters | null;
  signal?: AbortSignal;
}): Promise<ReadableStream<Uint8Array>> {
  let response: Response;
  try {
    response = await fetch(
      `/api/v1/conversations/${encodeURIComponent(params.conversationId)}/messages`,
      {
        method: "POST",
        credentials: "same-origin",
        headers: {
          Accept: "text/event-stream",
          "Content-Type": "application/json",
          "X-Requested-By": "web-app",
        },
        body: JSON.stringify({
          content: params.content,
          filters: params.filters ?? undefined,
        }),
        signal: params.signal,
      },
    );
  } catch (err) {
    if (params.signal?.aborted) {
      throw err;
    }
    throw new ApiClientError({
      httpStatus: 503,
      code: "service_unavailable",
      message: err instanceof Error ? err.message : "Network error reaching server.",
    });
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  if (!response.body) {
    throw new ApiClientError({
      httpStatus: 502,
      code: "llm_unavailable",
      message: "The answer service did not open a stream.",
    });
  }

  return response.body;
}

export function fetchCitation(citationId: string, signal?: AbortSignal): Promise<CitationDetail> {
  return apiRequest<CitationDetail>(`/api/v1/citations/${encodeURIComponent(citationId)}`, {
    signal,
  });
}

export function putFeedback(params: {
  messageId: string;
  rating: FeedbackRating;
  comment?: string | null;
}): Promise<FeedbackResponse> {
  return apiRequest<FeedbackResponse>(
    `/api/v1/messages/${encodeURIComponent(params.messageId)}/feedback`,
    {
      method: "PUT",
      body: {
        rating: params.rating,
        comment: params.comment ?? null,
      },
    },
  );
}

export function listGuides(repoId: string, signal?: AbortSignal): Promise<GuideListResponse> {
  return apiRequest<GuideListResponse>(`/api/v1/repos/${encodeURIComponent(repoId)}/guides`, {
    signal,
  });
}

export function createGuide(repoId: string): Promise<CreateGuideResponse> {
  return apiRequest<CreateGuideResponse>(`/api/v1/repos/${encodeURIComponent(repoId)}/guides`, {
    method: "POST",
  });
}

export function fetchGuideDetail(
  guideId: string,
  signal?: AbortSignal,
): Promise<GuideDetailResponse> {
  return apiRequest<GuideDetailResponse>(`/api/v1/guides/${encodeURIComponent(guideId)}`, {
    signal,
  });
}

export async function downloadGuideMarkdown(guideId: string): Promise<{
  filename: string;
  content: string;
}> {
  let response: Response;
  try {
    response = await fetch(`/api/v1/guides/${encodeURIComponent(guideId)}/download`, {
      method: "GET",
      credentials: "same-origin",
    });
  } catch (err) {
    throw new ApiClientError({
      httpStatus: 503,
      code: "service_unavailable",
      message: err instanceof Error ? err.message : "Network error downloading guide.",
    });
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  const filename = match?.[1] ?? `onboarding-guide-${guideId.slice(0, 8)}.md`;
  return { filename, content: await response.text() };
}

export function listRepoFiles(
  repoId: string,
  params: {
    path_prefix?: string | null;
    language?: string | null;
    method?: "ast" | "fallback" | "heading" | "mixed" | null;
    limit?: number;
    cursor?: string | null;
  } = {},
  signal?: AbortSignal,
): Promise<RepoFilesResponse> {
  const query = new URLSearchParams();
  if (params.path_prefix) query.set("path_prefix", params.path_prefix);
  if (params.language) query.set("language", params.language);
  if (params.method) query.set("method", params.method);
  if (params.limit !== undefined) query.set("limit", String(params.limit));
  if (params.cursor) query.set("cursor", params.cursor);
  const qs = query.toString();
  return apiRequest<RepoFilesResponse>(
    `/api/v1/repos/${encodeURIComponent(repoId)}/files${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export function fetchFileChunks(
  repoId: string,
  path: string,
  signal?: AbortSignal,
): Promise<FileChunksResponse> {
  const query = new URLSearchParams({ path });
  return apiRequest<FileChunksResponse>(
    `/api/v1/repos/${encodeURIComponent(repoId)}/files/chunks?${query.toString()}`,
    { signal },
  );
}
