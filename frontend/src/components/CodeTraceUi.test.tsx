import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../hooks/useSession";
import { ThemeProvider } from "../lib/theme";
import { MarkdownWithCitations, type SourceCitationItem } from "./MarkdownWithCitations";
import { ToastProvider } from "./Toast";

function renderAppAt(initialRoute: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <ToastProvider>
          <SessionProvider>
            <MemoryRouter initialEntries={[initialRoute]}>
              <AppRoutes />
            </MemoryRouter>
          </SessionProvider>
        </ToastProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

describe("CodeTrace v1.2 UI and citation rendering", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    window.localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
  });

  it("converts valid [n] markers only outside code spans/blocks and ignores unknown handles", () => {
    const onSelect = vi.fn();
    const citations: SourceCitationItem[] = [
      {
        id: "cit-1",
        ordinal: 1,
        label: "src/app.py:10-20",
        source_type: "code",
        file_path: "src/app.py",
        start_line: 10,
        end_line: 20,
      },
    ];

    render(
      <MarkdownWithCitations
        markdown={[
          "See handler [1] and literal `[1]` inline plus unknown [99].",
          "",
          "```python",
          "items = arr[1]",
          "```",
        ].join("\n")}
        citations={citations}
        onSelectCitation={onSelect}
      />,
    );

    const buttons = screen.getAllByRole("button", { name: /Source 1:/i });
    expect(buttons).toHaveLength(1);
    expect(screen.getByText(/\[99\]/)).toBeInTheDocument();
    expect(screen.getByText("items = arr[1]")).toBeInTheDocument();

    fireEvent.click(buttons[0]!);
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect.mock.calls[0]?.[0].ordinal).toBe(1);
  });

  it("renders CodeTrace Landing S1, toggles theme, and opens/closes S6 SourceViewer on Esc", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/v1/me")) {
          return Promise.resolve(
            new Response(JSON.stringify({ user: null }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              day: "2026-12-12",
              resets_at: "2026-12-13T00:00:00Z",
              limits: { question: { limit: 10, used: 0, remaining: 10 }, guide: null },
              repos: null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }),
    );

    renderAppAt("/");

    expect(await screen.findByText("CodeTrace")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "Ask how any public codebase works, with exact sources.",
    );
    expect(
      await screen.findByRole("link", { name: "Explore sample repository" }),
    ).toHaveAttribute("href", "/sample");

    // Toggle dark/light theme via TopBar IconButton
    const themeToggle = screen.getByRole("button", { name: /Switch to (dark|light) theme/i });
    const initialTheme = document.documentElement.getAttribute("data-theme");
    fireEvent.click(themeToggle);
    expect(document.documentElement.getAttribute("data-theme")).not.toBe(initialTheme);

    // Click inline [1] chip to open S6 SourceViewer, then close with Escape
    const chip = screen.getByRole("button", { name: /Source 1:/i });
    fireEvent.click(chip);
    expect(await screen.findByRole("complementary", { name: "Source viewer" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open on GitHub/i })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("complementary", { name: "Source viewer" })).not.toBeInTheDocument();
    });
  });

  it("shows all four RepoTabs and sample inspector data in read-only /sample/inspector mode", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/v1/me")) {
          return Promise.resolve(
            new Response(JSON.stringify({ user: null }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        if (url.includes("/api/v1/usage")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                day: "2026-12-12",
                resets_at: "2026-12-13T00:00:00Z",
                limits: { question: { limit: 10, used: 0, remaining: 10 }, guide: null },
                repos: null,
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        if (url.includes("/api/v1/sample")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                id: "11111111-1111-1111-1111-111111111111",
                github_owner: "pallets",
                github_name: "itsdangerous",
                default_branch: "main",
                status: "ready",
                indexed_sha: "672971d66a2ef9f85151e53283113f33d642dabd",
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        if (url.includes("/files/chunks")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                path: "src/itsdangerous/timed.py",
                items: [
                  {
                    chunk_index: 0,
                    symbol_name: "unsign",
                    qualified_symbol_name: "TimestampSigner.unsign",
                    symbol_kind: "method",
                    parent_symbol: "TimestampSigner",
                    start_line: 72,
                    end_line: 118,
                    chunking_method: "ast",
                    token_count: 145,
                    text: "def unsign(self, value):\n    return value",
                  },
                ],
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        if (url.includes("/files")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                items: [
                  {
                    path: "src/itsdangerous/timed.py",
                    language: "python",
                    chunk_count: 3,
                    chunking_method: "ast",
                  },
                ],
                next_cursor: null,
                summary: { ast_files: 1, fallback_files: 0 },
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        return Promise.resolve(new Response("{}", { status: 404 }));
      }),
    );

    renderAppAt("/sample/inspector");

    expect(await screen.findByText("Sample repo · Read-only")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Ask" })).toHaveAttribute("href", "/sample");
    expect(screen.getByRole("tab", { name: "Guide" })).toHaveAttribute("href", "/sample/guide");
    expect(screen.getByRole("tab", { name: "Files" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Settings" })).toHaveAttribute(
      "href",
      "/sample/settings",
    );

    expect(await screen.findByText("TimestampSigner.unsign")).toBeInTheDocument();
    expect(screen.getByText(/100% of code files parsed into complete AST/)).toBeInTheDocument();
  });

  it("opens a blank chat when clicking New thread on WorkspacePage instead of snapping back", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/v1/me")) {
          return Promise.resolve(
            new Response(JSON.stringify({ user: null }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        if (url.includes("/api/v1/usage")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                day: "2026-12-13",
                resets_at: "2026-12-14T00:00:00Z",
                limits: { question: { limit: 10, used: 1, remaining: 9 }, guide: null },
                repos: null,
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        if (url.includes("/api/v1/sample")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                id: "11111111-1111-1111-1111-111111111111",
                github_owner: "pallets",
                github_name: "itsdangerous",
                default_branch: "main",
                status: "ready",
                indexed_sha: "672971d66a2ef9f85151e53283113f33d642dabd",
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        if (url.includes("/starter-questions")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({ items: ["How does Signer work?"] }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        if (url.includes("/api/v1/conversations/conv-1")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                conversation: {
                  id: "conv-1",
                  repo_id: "11111111-1111-1111-1111-111111111111",
                  title: "Old chat",
                  created_at: "2026-12-13T00:00:00Z",
                  updated_at: "2026-12-13T00:00:00Z",
                },
                messages: [
                  {
                    id: "m1",
                    role: "user",
                    content: "Existing question from old thread",
                    status: "complete",
                    partially_unsupported: false,
                    citations: [],
                    created_at: "2026-12-13T00:00:00Z",
                    my_feedback: null,
                  },
                ],
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        if (url.includes("/conversations")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                items: [
                  {
                    id: "conv-1",
                    repo_id: "11111111-1111-1111-1111-111111111111",
                    preview: "Existing question from old thread",
                    created_at: "2026-12-13T00:00:00Z",
                    updated_at: "2026-12-13T00:00:00Z",
                  },
                ],
                next_cursor: null,
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        return Promise.resolve(new Response("{}", { status: 404 }));
      }),
    );

    renderAppAt("/sample");

    expect(
      await screen.findByRole("heading", { name: "Existing question from old thread" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /New thread/i }));

    expect(
      await screen.findByRole("heading", { name: /Ask a question about pallets\/itsdangerous/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Existing question from old thread" }),
    ).not.toBeInTheDocument();
  });

  it("shows Stop indexing button on IndexingProgressPage and calls cancel endpoint", async () => {
    const cancelled = { value: false };
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/v1/me")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              user: { id: "u1", github_id: 1, username: "octo", avatar_url: null },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/v1/usage")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              day: "2026-12-13",
              resets_at: "2026-12-14T00:00:00Z",
              limits: {
                question: { limit: 50, used: 0, remaining: 50 },
                guide: { limit: 5, used: 0, remaining: 5 },
              },
              repos: { limit: 3, used: 1, remaining: 2 },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/v1/jobs/job-1/cancel") && init?.method === "POST") {
        cancelled.value = true;
        return Promise.resolve(
          new Response(
            JSON.stringify({
              job: {
                id: "job-1",
                repo_id: "repo-1",
                type: "index_full",
                status: "failed",
                stage: "embed",
                progress: { done: 25, total: 100 },
                warnings: [],
                error: { code: "job_canceled", message: "Indexing stopped by user." },
                can_retry: true,
                created_at: "2026-12-13T00:00:00Z",
                started_at: "2026-12-13T00:00:01Z",
                finished_at: "2026-12-13T00:00:02Z",
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      const currentJob = {
        id: "job-1",
        repo_id: "repo-1",
        type: "index_full",
        status: cancelled.value ? "failed" : "running",
        stage: "embed",
        progress: { done: 25, total: 100 },
        warnings: [],
        error: cancelled.value
          ? { code: "job_canceled", message: "Indexing stopped by user." }
          : null,
        can_retry: cancelled.value,
        created_at: "2026-12-13T00:00:00Z",
        started_at: "2026-12-13T00:00:01Z",
        finished_at: cancelled.value ? "2026-12-13T00:00:02Z" : null,
      };
      if (url.includes("/api/v1/jobs/job-1")) {
        return Promise.resolve(
          new Response(JSON.stringify({ job: currentJob }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.includes("/api/v1/repos/repo-1")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: "repo-1",
              github_owner: "pallets",
              github_name: "blinker",
              default_branch: "main",
              is_sample: false,
              status: cancelled.value ? "failed" : "indexing",
              indexed_sha: null,
              last_indexed_at: null,
              counts: { files: 0, chunks: 0 },
              capabilities: {
                can_ask: false,
                can_reindex: false,
                can_delete: true,
                can_inspect: false,
              },
              latest_job: currentJob,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAppAt("/repos/repo-1/indexing");

    const stopBtn = await screen.findByRole("button", { name: /Stop indexing/i });
    fireEvent.click(stopBtn);

    await waitFor(() => {
      expect(screen.getByText("Indexing stopped")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /Retry indexing/i })).toBeInTheDocument();
  });
});
