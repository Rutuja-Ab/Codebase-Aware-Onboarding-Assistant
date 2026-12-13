import { useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import { fetchRepoDetail, fetchSampleRepo, fetchUsage } from "../api/client";
import { useSession } from "../hooks/useSession";
import { useTheme } from "../lib/theme";
import { MoonIcon, SunIcon } from "./Icons";
import { QuotaIndicator } from "./States";

export function Layout({ children }: { children: ReactNode }) {
  const { user, isLoading, signOut, isSigningOut, getLoginUrl } = useSession();
  const { theme, toggleTheme } = useTheme();
  const location = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuWrapRef = useRef<HTMLDivElement | null>(null);
  const menuTriggerRef = useRef<HTMLButtonElement | null>(null);

  const currentPath = `${location.pathname}${location.search}`;
  const isSampleRoute = location.pathname === "/sample" || location.pathname.startsWith("/sample/");
  const repoMatch = /^\/repos\/([^/]+)(?:\/(guide|inspector|settings|indexing))?/.exec(
    location.pathname,
  );
  const activeRepoId = repoMatch?.[1] && repoMatch[1] !== "new" ? repoMatch[1] : null;
  const activeRepoSub = repoMatch?.[2] ?? null;

  const usageQuery = useQuery({
    queryKey: ["usage"],
    queryFn: ({ signal }) => fetchUsage(signal),
    retry: false,
    staleTime: 30_000,
  });

  const sampleQuery = useQuery({
    queryKey: ["sample-repo"],
    queryFn: ({ signal }) => fetchSampleRepo(signal),
    enabled: isSampleRoute,
    retry: false,
    staleTime: 60_000,
  });

  const repoQuery = useQuery({
    queryKey: ["repo", activeRepoId],
    queryFn: ({ signal }) => fetchRepoDetail(activeRepoId!, signal),
    enabled: Boolean(activeRepoId),
    retry: false,
    staleTime: 30_000,
  });

  useEffect(() => {
    setMenuOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!menuOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenuOpen(false);
        menuTriggerRef.current?.focus();
      }
    };
    const onClickOutside = (event: MouseEvent) => {
      if (menuWrapRef.current && !menuWrapRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("mousedown", onClickOutside);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("mousedown", onClickOutside);
    };
  }, [menuOpen]);

  const inRepoWorkspace = Boolean(activeRepoId || isSampleRoute);
  const repoDisplayName = activeRepoId
    ? repoQuery.data
      ? `${repoQuery.data.github_owner}/${repoQuery.data.github_name}`
      : activeRepoId.slice(0, 8)
    : sampleQuery.data
      ? `${sampleQuery.data.github_owner}/${sampleQuery.data.github_name}`
      : "sample repository";

  const tabBase = isSampleRoute ? "/sample" : `/repos/${activeRepoId}`;
  const isAskActive = isSampleRoute
    ? location.pathname === "/sample"
    : Boolean(activeRepoId && !activeRepoSub);
  const isGuideActive = isSampleRoute
    ? location.pathname === "/sample/guide"
    : activeRepoSub === "guide";
  const isFilesActive = isSampleRoute
    ? location.pathname === "/sample/inspector"
    : activeRepoSub === "inspector";
  const isSettingsActive = isSampleRoute
    ? location.pathname === "/sample/settings"
    : activeRepoSub === "settings";

  const showSampleReadOnlyPill =
    inRepoWorkspace && (!user || isSampleRoute || Boolean(repoQuery.data?.is_sample));
  const questionQuota = usageQuery.data?.limits.question;

  return (
    <div>
      <a href="#main-content" className="skip-link">
        Skip to content
      </a>

      <header className="topbar">
        <div className="topbar__left">
          <Link to={user ? "/repos" : "/"} className="wordmark">
            <span className="wordmark__square" aria-hidden="true" />
            <span>CodeTrace</span>
          </Link>

          {inRepoWorkspace ? (
            <>
              <span className="topbar__divider" aria-hidden="true" />
              <nav className="breadcrumb" aria-label="Breadcrumb">
                <Link to={user ? "/repos" : "/"} className="breadcrumb__link">
                  {user ? "Repositories" : "Sample"}
                </Link>
                <span aria-hidden="true">/</span>
                <span className="breadcrumb__repo mono" title={repoDisplayName}>
                  {repoDisplayName}
                </span>
              </nav>

              <span className="topbar__divider" aria-hidden="true" />

              <nav className="repo-tabs" role="tablist" aria-label="Repository workspace">
                <Link
                  to={tabBase}
                  role="tab"
                  aria-selected={isAskActive}
                  className={`repo-tab ${isAskActive ? "repo-tab--active" : ""}`}
                >
                  Ask
                </Link>
                <Link
                  to={`${tabBase}/guide`}
                  role="tab"
                  aria-selected={isGuideActive}
                  className={`repo-tab ${isGuideActive ? "repo-tab--active" : ""}`}
                >
                  Guide
                </Link>
                <Link
                  to={`${tabBase}/inspector`}
                  role="tab"
                  aria-selected={isFilesActive}
                  className={`repo-tab ${isFilesActive ? "repo-tab--active" : ""}`}
                >
                  Files
                </Link>
                <Link
                  to={`${tabBase}/settings`}
                  role="tab"
                  aria-selected={isSettingsActive}
                  className={`repo-tab ${isSettingsActive ? "repo-tab--active" : ""}`}
                >
                  Settings
                </Link>
              </nav>
            </>
          ) : null}
        </div>

        <div className="topbar__right">
          {showSampleReadOnlyPill ? (
            <span className="sample-pill">Sample repo · Read-only</span>
          ) : null}

          {questionQuota && !inRepoWorkspace ? (
            <QuotaIndicator
              remaining={questionQuota.remaining}
              resetsAt={usageQuery.data?.resets_at}
            />
          ) : null}

          <button
            type="button"
            className="icon-btn"
            onClick={toggleTheme}
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            title={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
          >
            {theme === "dark" ? <SunIcon /> : <MoonIcon />}
          </button>

          {isLoading ? (
            <span style={{ fontSize: "13px", color: "var(--text-muted)" }}>Checking…</span>
          ) : user ? (
            <div className="popover-wrap" ref={menuWrapRef}>
              <button
                ref={menuTriggerRef}
                type="button"
                className="btn btn--ghost btn--sm mono"
                aria-expanded={menuOpen}
                aria-haspopup="menu"
                onClick={() => setMenuOpen((prev) => !prev)}
              >
                @{user.username}
              </button>
              {menuOpen ? (
                <div className="popover-menu" role="menu">
                  <Link
                    to="/repos"
                    role="menuitem"
                    className="btn btn--ghost btn--sm"
                    style={{ justifyContent: "flex-start" }}
                  >
                    Repositories
                  </Link>
                  <button
                    type="button"
                    role="menuitem"
                    className="btn btn--ghost btn--sm"
                    style={{ justifyContent: "flex-start" }}
                    disabled={isSigningOut}
                    onClick={() => void signOut()}
                  >
                    {isSigningOut ? "Signing out…" : "Sign out"}
                  </button>
                </div>
              ) : null}
            </div>
          ) : (
            <a href={getLoginUrl(currentPath)} className="btn btn--secondary btn--sm">
              Sign in with GitHub
            </a>
          )}
        </div>
      </header>

      {children}
    </div>
  );
}
