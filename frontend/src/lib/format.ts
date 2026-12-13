/** Data display formatting utilities (DESIGN.md §6.7). */

export function shortSha(sha: string | null | undefined): string {
  if (!sha) return "—";
  return sha.slice(0, 7);
}

export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "0";
  }
  return value.toLocaleString("en-US");
}

export function middleTruncatePath(path: string, maxLen = 46): string {
  if (path.length <= maxLen) return path;
  const parts = path.split("/");
  if (parts.length <= 2) {
    const keep = Math.max(8, Math.floor((maxLen - 1) / 2));
    return `${path.slice(0, keep)}…${path.slice(-keep)}`;
  }
  const filename = parts[parts.length - 1] ?? path;
  const first = parts[0] ?? "";
  if (first.length + filename.length + 5 >= maxLen) {
    const tailKeep = Math.max(12, maxLen - first.length - 4);
    return `${first}/…/${filename.slice(-tailKeep)}`;
  }
  const remaining = maxLen - first.length - filename.length - 4;
  let middle = "";
  for (let i = 1; i < parts.length - 1; i++) {
    const segment = parts[i];
    if (!segment) continue;
    const candidate = middle ? `${middle}/${segment}` : segment;
    if (candidate.length <= remaining) {
      middle = candidate;
    } else {
      break;
    }
  }
  return middle ? `${first}/${middle}/…/${filename}` : `${first}/…/${filename}`;
}

export function formatAbsoluteTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString();
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const diffSec = Math.round((Date.now() - date.getTime()) / 1000);
  if (diffSec < 45) return "just now";
  const diffMin = Math.round(diffSec / 60);
  if (diffMin < 60) return `${diffMin} minute${diffMin === 1 ? "" : "s"} ago`;
  const diffHours = Math.round(diffMin / 60);
  if (diffHours < 24) return `${diffHours} hour${diffHours === 1 ? "" : "s"} ago`;
  const diffDays = Math.round(diffHours / 24);
  if (diffDays < 30) return `${diffDays} day${diffDays === 1 ? "" : "s"} ago`;
  return date.toLocaleDateString();
}

export function formatResetTime(iso: string | null | undefined): string {
  if (!iso) return "00:00 UTC";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
