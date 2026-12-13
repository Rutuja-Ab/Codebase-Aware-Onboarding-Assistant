import DOMPurify from "dompurify";
import { Marked } from "marked";

const FORBIDDEN_TAGS = [
  "script",
  "style",
  "iframe",
  "object",
  "embed",
  "svg",
  "math",
  "img",
  "picture",
  "source",
  "video",
  "audio",
  "form",
  "input",
  "textarea",
  "select",
  "button",
];

const FORBIDDEN_ATTR = ["style", "onerror", "onload", "onclick", "onmouseover", "srcset"];

function isAllowedHttpsUrl(rawHref: string | null): string | null {
  if (!rawHref) {
    return null;
  }
  try {
    const parsed = new URL(rawHref.trim());
    if (parsed.protocol === "https:") {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

function createSafeMarked(): Marked {
  const instance = new Marked({
    gfm: true,
    breaks: false,
  });

  instance.use({
    renderer: {
      // Strip raw HTML typed inside untrusted repository text or model output.
      html(): string {
        return "";
      },
      // Block Markdown images so remote image requests cannot exfiltrate data.
      image({ text }): string {
        const safeLabel = (text ?? "").replace(/[<>]/g, "").trim();
        return safeLabel ? `[image omitted: ${safeLabel}]` : "[image omitted]";
      },
    },
  });

  return instance;
}

const _marked = createSafeMarked();

let _hookRegistered = false;
function ensurePurifyHook(): void {
  if (_hookRegistered) {
    return;
  }
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A") {
      const safeHref = isAllowedHttpsUrl(node.getAttribute("href"));
      if (safeHref) {
        node.setAttribute("href", safeHref);
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      } else {
        node.removeAttribute("href");
        node.removeAttribute("target");
        node.removeAttribute("rel");
      }
    }
  });
  _hookRegistered = true;
}

/**
 * Render Markdown safely to HTML:
 * - Raw HTML blocks/inline tags removed
 * - All images/media blocked
 * - Only https:// links kept, always with target="_blank" rel="noopener noreferrer"
 */
export function renderSafeMarkdownHtml(markdown: string): string {
  if (!markdown) {
    return "";
  }
  ensurePurifyHook();
  const rendered = _marked.parse(markdown, { async: false });
  return DOMPurify.sanitize(rendered, {
    FORBID_TAGS: FORBIDDEN_TAGS,
    FORBID_ATTR: FORBIDDEN_ATTR,
    ALLOW_DATA_ATTR: false,
  });
}
