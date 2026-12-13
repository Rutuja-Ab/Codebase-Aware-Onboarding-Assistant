import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { XIcon } from "./Icons";

interface ModalDialogProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
}

export function ModalDialog({ open, title, onClose, children }: ModalDialogProps) {
  const headingId = useId();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;
    const focusables = panel?.querySelectorAll<HTMLElement>(
      'button:not(:disabled), input:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
    );
    focusables?.[0]?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === "Tab" && panel) {
        const list = Array.from(
          panel.querySelectorAll<HTMLElement>(
            'button:not(:disabled), input:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
          ),
        );
        if (list.length === 0) return;
        const first = list[0];
        const last = list[list.length - 1];
        if (!first || !last) return;
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        className="modal-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "12px",
            marginBottom: "12px",
          }}
        >
          <h2 id={headingId} className="h2-section" style={{ margin: 0 }}>
            {title}
          </h2>
          <button
            type="button"
            className="icon-btn icon-btn--sm"
            onClick={onClose}
            aria-label="Close dialog"
            title="Close"
          >
            <XIcon />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

interface ConfirmDeleteRepoDialogProps {
  open: boolean;
  repoSlug: string;
  isDeleting: boolean;
  error: string | null;
  onConfirm: () => void;
  onClose: () => void;
}

export function ConfirmDeleteRepoDialog({
  open,
  repoSlug,
  isDeleting,
  error,
  onConfirm,
  onClose,
}: ConfirmDeleteRepoDialogProps) {
  const [typed, setTyped] = useState("");
  const inputId = useId();

  useEffect(() => {
    if (open) setTyped("");
  }, [open]);

  const matches = typed.trim() === repoSlug;

  return (
    <ModalDialog open={open} title="Delete repository" onClose={onClose}>
      <p style={{ margin: "0 0 12px", fontSize: "14px", color: "var(--text-muted)" }}>
        This permanently removes <span className="mono">{repoSlug}</span> along with its indexed
        chunks, guides, and conversation threads. Type <span className="mono">{repoSlug}</span> to
        confirm.
      </p>

      {error ? (
        <div className="inline-alert inline-alert--danger" role="alert" style={{ marginBottom: "12px" }}>
          {error}
        </div>
      ) : null}

      <div className="field" style={{ marginBottom: "16px" }}>
        <label htmlFor={inputId} className="field__label">
          Repository name
        </label>
        <input
          id={inputId}
          type="text"
          className="input input--mono"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          placeholder={repoSlug}
          autoComplete="off"
        />
      </div>

      <div style={{ display: "flex", justifyContent: "flex-end", gap: "8px" }}>
        <button type="button" className="btn btn--secondary" onClick={onClose} disabled={isDeleting}>
          Cancel
        </button>
        <button
          type="button"
          className="btn btn--danger-solid"
          disabled={!matches || isDeleting}
          onClick={onConfirm}
        >
          {isDeleting ? "Deleting…" : "Delete repository"}
        </button>
      </div>
    </ModalDialog>
  );
}

export function PrivacyDisclosureDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  return (
    <ModalDialog open={open} title="Data and privacy disclosure" onClose={onClose}>
      <div style={{ display: "grid", gap: "12px", fontSize: "14px", color: "var(--text-muted)" }}>
        <p style={{ margin: 0 }}>
          CodeTrace indexes <strong>public GitHub repositories only</strong>. Source archives are
          parsed in memory into AST chunks and temporary extraction directories are removed after
          indexing.
        </p>
        <p style={{ margin: 0 }}>
          Repository chunks and your questions are sent to the configured embedding and LLM provider
          (Google Gemini) strictly inside delimited data blocks to generate grounded answers and
          guides.
        </p>
        <p style={{ margin: 0 }}>
          Signing in with GitHub uses minimal OAuth scopes and stores your encrypted token and
          salted session hash server-side. Deleting a repository permanently removes its chunks,
          threads, and guides.
        </p>
      </div>
      <div style={{ display: "flex", justifyContent: "flex-end", marginTop: "16px" }}>
        <button type="button" className="btn btn--primary" onClick={onClose}>
          Close
        </button>
      </div>
    </ModalDialog>
  );
}
