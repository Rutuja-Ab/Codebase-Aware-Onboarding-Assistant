import { Link, useLocation } from "react-router-dom";
import { ApiClientError } from "../api/client";
import { EmptyState, LoadingSkeleton } from "../components/States";
import { useSession } from "../hooks/useSession";

export function ErrorPage({
  kind = "not_found",
  error,
}: {
  kind?: "not_found" | "session_expired" | "generic";
  error?: unknown;
}) {
  const location = useLocation();
  const { user, getLoginUrl } = useSession();

  const requestId = error instanceof ApiClientError ? error.requestId : null;

  const heading =
    kind === "session_expired"
      ? "Your session expired"
      : kind === "generic"
        ? "Something went wrong"
        : "We couldn't find that page";

  const description =
    kind === "session_expired"
      ? "Sign in with GitHub to continue to this workspace."
      : kind === "generic"
        ? "An unexpected error occurred while loading this view. Try again or return to your repositories."
        : "The repository may be private, deleted, or the link may be incorrect.";

  return (
    <main id="main-content" className="page page--form">
      <EmptyState
        title={heading}
        description={description}
        actions={
          <div style={{ display: "grid", gap: "12px", width: "100%" }}>
            <div style={{ display: "flex", gap: "12px", flexWrap: "wrap" }}>
              {kind === "session_expired" ? (
                <a
                  href={getLoginUrl(`${location.pathname}${location.search}`)}
                  className="btn btn--primary"
                >
                  Sign in with GitHub
                </a>
              ) : user ? (
                <Link to="/repos" className="btn btn--primary">
                  Back to repositories
                </Link>
              ) : (
                <Link to="/" className="btn btn--primary">
                  Back to home
                </Link>
              )}
              <Link to="/" className="btn btn--secondary">
                Home
              </Link>
            </div>
            {requestId ? (
              <div className="mono" style={{ fontSize: "12px", color: "var(--text-muted)" }}>
                Request ID: {requestId}
              </div>
            ) : null}
          </div>
        }
      />
    </main>
  );
}

export function RequireAuth({ children }: { children: JSX.Element }) {
  const { user, isLoading } = useSession();
  if (isLoading) {
    return (
      <main id="main-content" className="page page--form">
        <LoadingSkeleton lines={3} label="Loading session" />
      </main>
    );
  }
  if (!user) {
    return <ErrorPage kind="session_expired" />;
  }
  return children;
}
