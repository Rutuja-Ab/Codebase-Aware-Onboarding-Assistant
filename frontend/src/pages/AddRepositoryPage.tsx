import { useId, useRef, useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiClientError, createRepo, formatApiErrorMessage } from "../api/client";
import { PrivacyDisclosureDialog } from "../components/ConfirmDialog";
import { AlertIcon } from "../components/Icons";

function isValidRepoInput(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > 200) return false;
  const urlPattern =
    /^https:\/\/(www\.)?github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+(\.git)?\/?$/i;
  const slugPattern = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
  return urlPattern.test(trimmed) || slugPattern.test(trimmed);
}

export function AddRepositoryPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [url, setUrl] = useState(searchParams.get("url") ?? "");
  const [submittedOnce, setSubmittedOnce] = useState(false);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [privacyOpen, setPrivacyOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const inputId = useId();
  const descId = useId();

  const createMutation = useMutation({
    mutationFn: (repoUrl: string) => createRepo(repoUrl),
    onSuccess: async (created) => {
      await queryClient.invalidateQueries({ queryKey: ["repos"] });
      await queryClient.invalidateQueries({ queryKey: ["usage"] });
      navigate(`/repos/${created.repo.id}/indexing`, { replace: true });
    },
    onError: (err) => {
      if (err instanceof ApiClientError) {
        if (
          err.code === "repo_url_invalid" ||
          err.code === "repo_not_found_on_github" ||
          err.code === "repo_not_public" ||
          err.code === "repo_too_large"
        ) {
          setFieldError(formatApiErrorMessage(err));
          setBannerError(null);
          inputRef.current?.focus();
          return;
        }
        setBannerError(formatApiErrorMessage(err));
        return;
      }
      setBannerError(err instanceof Error ? err.message : "Unable to add repository.");
    },
  });

  const validateValue = (val: string): string | null => {
    if (!isValidRepoInput(val)) {
      return "Enter a valid public GitHub repository URL, such as https://github.com/owner/repository.";
    }
    return null;
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    setSubmittedOnce(true);
    const localError = validateValue(url);
    if (localError) {
      setFieldError(localError);
      setBannerError(null);
      inputRef.current?.focus();
      return;
    }
    setFieldError(null);
    setBannerError(null);
    createMutation.mutate(url.trim());
  };

  return (
    <main id="main-content" className="page page--form">
      <section className="panel">
        <h1 className="h1-page" style={{ marginBottom: "16px" }}>
          Add repository
        </h1>

        {bannerError ? (
          <div
            className="inline-alert inline-alert--danger"
            role="alert"
            style={{ marginBottom: "16px" }}
          >
            <AlertIcon />
            <span>{bannerError}</span>
          </div>
        ) : null}

        <form onSubmit={handleSubmit} noValidate style={{ display: "grid", gap: "16px" }}>
          <div className="field">
            <label htmlFor={inputId} className="field__label">
              Public GitHub repository URL
            </label>
            <input
              ref={inputRef}
              id={inputId}
              type="url"
              className={`input input--mono ${fieldError ? "input--error" : ""}`}
              placeholder="https://github.com/owner/repository"
              value={url}
              onChange={(e) => {
                setUrl(e.target.value);
                if (fieldError) setFieldError(null);
              }}
              onBlur={() => {
                if (submittedOnce) {
                  setFieldError(validateValue(url));
                }
              }}
              aria-describedby={descId}
            />
            {fieldError ? (
              <div id={descId} className="field__error">
                <AlertIcon />
                <span>{fieldError}</span>
              </div>
            ) : (
              <div id={descId} className="field__helper">
                Example: https://github.com/owner/repository
              </div>
            )}
          </div>

          <div className="inline-alert inline-alert--neutral">
            <div>
              Only public GitHub repositories are supported (up to 2,000 files / 50 MB).{" "}
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                style={{ textDecoration: "underline", padding: 0, minHeight: "auto" }}
                onClick={() => setPrivacyOpen(true)}
              >
                Data & privacy disclosure
              </button>
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
            <button
              type="submit"
              className="btn btn--primary"
              disabled={createMutation.isPending}
            >
              {createMutation.isPending ? "Starting indexing…" : "Start indexing"}
            </button>
            <Link to="/repos" className="btn btn--ghost">
              Cancel
            </Link>
          </div>
        </form>
      </section>

      <PrivacyDisclosureDialog open={privacyOpen} onClose={() => setPrivacyOpen(false)} />
    </main>
  );
}
