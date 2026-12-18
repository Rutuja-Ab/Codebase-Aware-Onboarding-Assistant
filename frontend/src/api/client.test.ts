import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClientError, apiRequest, buildGithubLoginUrl, formatApiErrorMessage } from "./client";

describe("API client error mapping and CSRF headers", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("attaches X-Requested-By CSRF header on mutations and omits it on GET", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ user: null }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    await apiRequest("/api/v1/me");
    const getInit = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect((getInit.headers as Record<string, string>)["X-Requested-By"]).toBeUndefined();

    await apiRequest("/api/v1/auth/logout", { method: "POST" });
    const postInit = fetchMock.mock.calls[1]?.[1] as RequestInit;
    expect((postInit.headers as Record<string, string>)["X-Requested-By"]).toBe("web-app");
    expect(postInit.credentials).toBe("same-origin");
  });

  it("maps every documented API §8.2 error code and Retry-After cleanly", async () => {
    const codes = [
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
    ];

    for (const code of codes) {
      const fetchMock = vi.fn().mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            error: {
              code,
              message: `Simulated ${code}`,
              details: code === "quota_exceeded" ? { limit: "question", resets_at: "00:00 UTC" } : undefined,
              retry_after: code === "rate_limited" ? 42 : undefined,
              request_id: "req-123",
            },
          }),
          { status: code === "not_found" ? 404 : 429, headers: { "Retry-After": "42" } },
        ),
      );
      vi.stubGlobal("fetch", fetchMock);

      await expect(apiRequest("/api/v1/test")).rejects.toSatisfy((err: unknown) => {
        expect(err).toBeInstanceOf(ApiClientError);
        const apiErr = err as ApiClientError;
        expect(apiErr.code).toBe(code);
        expect(apiErr.requestId).toBe("req-123");
        expect(formatApiErrorMessage(apiErr)).toBeTruthy();
        return true;
      });
    }
  });

  it("sanitizes unsafe return_to values in login URLs", () => {
    expect(buildGithubLoginUrl("/repos")).toBe("/api/v1/auth/github/login?return_to=%2Frepos");
    expect(buildGithubLoginUrl("https://evil.com")).toBe("/api/v1/auth/github/login");
    expect(buildGithubLoginUrl("//evil.com")).toBe("/api/v1/auth/github/login");
  });

  it("formats global demo question quota exhaustion with walkthrough guidance", () => {
    const err = new ApiClientError({
      httpStatus: 429,
      code: "quota_exceeded",
      message: "Live demo daily limit reached.",
      details: { limit: "global_question", resets_at: "2026-12-19T00:00:00Z" },
      retryAfter: 3600,
    });
    expect(formatApiErrorMessage(err)).toContain("Demo daily limit reached");
    expect(formatApiErrorMessage(err)).toContain("walkthrough video");
    expect(formatApiErrorMessage(err)).toContain("2026-12-19T00:00:00Z");
  });
});
