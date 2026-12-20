import { useId, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { PrivacyDisclosureDialog } from "../components/ConfirmDialog";
import { AlertIcon } from "../components/Icons";
import {
  MarkdownWithCitations,
  type SourceCitationItem,
} from "../components/MarkdownWithCitations";
import { SourceList } from "../components/SourceList";
import { SourceViewer } from "../components/SourceViewer";
import { ErrorBanner, LoadingSkeleton } from "../components/States";
import { useSession } from "../hooks/useSession";

const AUTH_ERROR_MESSAGES: Record<string, string> = {
  state_mismatch: "GitHub sign-in verification expired. Try signing in again.",
  access_denied: "GitHub sign-in was canceled. You can try again anytime.",
  provider_error: "GitHub authentication could not be completed. Try again shortly.",
};

const PREVIEW_QUESTION = "How does TimestampSigner.unsign enforce max_age?";
const PREVIEW_ANSWER_MD =
  "`TimestampSigner.unsign` delegates signature verification to `Signer.unsign` [1], splits out the base64-encoded epoch timestamp, and raises `SignatureExpired` when `age > max_age` [2]. Documented behavior guarantees deterministic expiry checks across restarts [3].";

const PREVIEW_CITATIONS: SourceCitationItem[] = [
  {
    id: null,
    ordinal: 1,
    label: "src/itsdangerous/timed.py:132-168",
    source_type: "code",
    file_path: "src/itsdangerous/timed.py",
    start_line: 132,
    end_line: 168,
    commit_sha: "672971d66a2ef9f85151e53283113f33d642dabd",
    github_url:
      "https://github.com/pallets/itsdangerous/blob/672971d66a2ef9f85151e53283113f33d642dabd/src/itsdangerous/timed.py#L132-L168",
    snippet: [
      "def unsign(self, signed_value: str | bytes, max_age: int | None = None, return_timestamp: bool = False):",
      "    try:",
      "        result = super().unsign(signed_value)",
      "        sig_error = None",
      "    except BadSignature as ex:",
      "        sig_error = ex",
      "        result = ex.payload or b\"\"",
    ].join("\n"),
  },
  {
    id: null,
    ordinal: 2,
    label: "src/itsdangerous/timed.py:169-192",
    source_type: "code",
    file_path: "src/itsdangerous/timed.py",
    start_line: 169,
    end_line: 192,
    commit_sha: "672971d66a2ef9f85151e53283113f33d642dabd",
    github_url:
      "https://github.com/pallets/itsdangerous/blob/672971d66a2ef9f85151e53283113f33d642dabd/src/itsdangerous/timed.py#L169-L192",
    snippet: [
      "if max_age is not None:",
      "    if age > max_age:",
      "        raise SignatureExpired(",
      "            f'Signature age {age} > {max_age} seconds',",
      "            payload=value,",
      "            date_signed=timestamp,",
      "        )",
    ].join("\n"),
  },
  {
    id: null,
    ordinal: 3,
    label: "docs/timed.rst:18-41",
    source_type: "doc",
    file_path: "docs/timed.rst",
    start_line: 18,
    end_line: 41,
    commit_sha: "672971d66a2ef9f85151e53283113f33d642dabd",
    github_url:
      "https://github.com/pallets/itsdangerous/blob/672971d66a2ef9f85151e53283113f33d642dabd/docs/timed.rst#L18-L41",
    snippet: [
      "TimestampSigner records the current UTC epoch alongside the payload.",
      "Passing max_age to unsign rejects tokens older than max_age seconds.",
    ].join("\n"),
  },
];

function isValidPublicGithubInput(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return false;
  const fullUrl = /^(https?:\/\/)?(www\.)?github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+(\.git)?\/?$/i;
  const ownerRepo = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
  return fullUrl.test(trimmed) || ownerRepo.test(trimmed);
}

export function LandingPage() {
  const { user, isLoading, isError, error, refetchSession, getLoginUrl } = useSession();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [tryUrl, setTryUrl] = useState("");
  const [tryError, setTryError] = useState<string | null>(null);
  const [privacyOpen, setPrivacyOpen] = useState(false);
  const [activeCitation, setActiveCitation] = useState<SourceCitationItem | null>(null);
  const lastTriggerRef = useRef<HTMLElement | null>(null);
  const tryInputRef = useRef<HTMLInputElement | null>(null);
  const tryInputId = useId();
  const tryErrorId = useId();

  const authErrorCode = searchParams.get("auth_error");
  const authErrorMessage = authErrorCode ? AUTH_ERROR_MESSAGES[authErrorCode] : null;

  const handleTrySubmit = (event: FormEvent) => {
    event.preventDefault();
    const cleaned = tryUrl.trim();
    if (!isValidPublicGithubInput(cleaned)) {
      setTryError(
        "Enter a valid public GitHub repository URL, such as https://github.com/owner/repository.",
      );
      tryInputRef.current?.focus();
      return;
    }
    setTryError(null);
    const normalized = cleaned.startsWith("http")
      ? cleaned
      : cleaned.startsWith("github.com")
        ? `https://${cleaned}`
        : `https://github.com/${cleaned}`;
    const target = `/repos/new?url=${encodeURIComponent(normalized)}`;
    if (user) {
      navigate(target);
    } else {
      window.location.assign(getLoginUrl(target));
    }
  };

  return (
    <div style={{ display: "flex", minHeight: "calc(100vh - var(--header-height))" }}>
      <main id="main-content" className="page page--reading" style={{ flex: 1 }}>
        {authErrorMessage ? (
          <div
            className="inline-alert inline-alert--danger"
            role="alert"
            style={{ marginBottom: "24px" }}
          >
            <AlertIcon />
            <span>{authErrorMessage}</span>
          </div>
        ) : null}

        {isError ? (
          <div style={{ marginBottom: "24px" }}>
            <ErrorBanner error={error} onRetry={() => void refetchSession()} />
          </div>
        ) : null}

        <section>
          <h1 className="h1-landing">
            Ask how any public codebase works,{" "}
            <span className="headline-underline">with exact sources</span>.
          </h1>
          <p className="lead-text">
            Index any public GitHub repository into syntax-aware code chunks. Get grounded
            architectural answers linked directly to files, commits, and line numbers.
          </p>

          {isLoading ? (
            <LoadingSkeleton lines={2} label="Checking session" />
          ) : (
            <div style={{ display: "flex", gap: "12px", flexWrap: "wrap", alignItems: "center" }}>
              <Link to="/sample" className="btn btn--primary">
                Explore sample repository
              </Link>
              {user ? (
                <Link to="/repos" className="btn btn--secondary">
                  Go to repositories
                </Link>
              ) : (
                <a href={getLoginUrl("/repos")} className="btn btn--secondary">
                  Sign in with GitHub
                </a>
              )}
            </div>
          )}

          <form className="instant-try-form" onSubmit={handleTrySubmit} noValidate>
            <div className="field" style={{ flex: 1 }}>
              <label htmlFor={tryInputId} className="field__label">
                Try a public URL
              </label>
              <input
                ref={tryInputRef}
                id={tryInputId}
                type="url"
                className={`input input--mono ${tryError ? "input--error" : ""}`}
                placeholder="github.com/vercel/next.js"
                value={tryUrl}
                onChange={(e) => {
                  setTryUrl(e.target.value);
                  if (tryError) setTryError(null);
                }}
                aria-describedby={tryError ? tryErrorId : undefined}
              />
              {tryError ? (
                <div id={tryErrorId} className="field__error">
                  <AlertIcon />
                  <span>{tryError}</span>
                </div>
              ) : null}
            </div>
            <button type="submit" className="btn btn--secondary">
              Explore
            </button>
          </form>
        </section>

        <section className="example-band" aria-label="Live evidence preview">
          <div style={{ fontSize: "12px", color: "var(--text-muted)", marginBottom: "8px" }}>
            Evidence preview · <span className="mono">pallets/itsdangerous</span> · click a source
            chip to inspect
          </div>
          <div style={{ fontSize: "18px", lineHeight: "28px", fontWeight: 600, marginBottom: "12px" }}>
            {PREVIEW_QUESTION}
          </div>
          <MarkdownWithCitations
            markdown={PREVIEW_ANSWER_MD}
            citations={PREVIEW_CITATIONS}
            onSelectCitation={(citation, triggerEl) => {
              lastTriggerRef.current = triggerEl;
              setActiveCitation(citation);
            }}
          />
          <SourceList
            citations={PREVIEW_CITATIONS}
            onSelect={(citation, triggerEl) => {
              lastTriggerRef.current = triggerEl;
              setActiveCitation(citation);
            }}
          />
        </section>

        <footer
          style={{
            marginTop: "32px",
            paddingTop: "16px",
            borderTop: "1px solid var(--border)",
            fontSize: "12px",
            color: "var(--text-muted)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: "12px",
          }}
        >
          <span>
            Public GitHub repositories only. Free hosting: the first load may take about a minute.
          </span>
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            style={{ textDecoration: "underline", padding: 0, minHeight: "auto" }}
            onClick={() => setPrivacyOpen(true)}
          >
            Data & privacy disclosure
          </button>
        </footer>
      </main>

      {activeCitation ? (
        <SourceViewer
          citation={activeCitation}
          variant="drawer"
          onClose={() => {
            setActiveCitation(null);
            lastTriggerRef.current?.focus();
          }}
        />
      ) : null}

      <PrivacyDisclosureDialog open={privacyOpen} onClose={() => setPrivacyOpen(false)} />
    </div>
  );
}
