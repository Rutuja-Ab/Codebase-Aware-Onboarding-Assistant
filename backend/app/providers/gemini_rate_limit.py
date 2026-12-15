"""Shared Gemini REST 429 / retryDelay / daily-quota detection helpers."""

import re

import httpx

_RETRY_DELAY_RE = re.compile(r"^(\d+(?:\.\d+)?)s$")
MAX_RATE_LIMIT_WAIT_SECONDS = 65.0


def extract_gemini_rate_limit_info(
    response: httpx.Response,
) -> tuple[float | None, str | None, bool]:
    """Extract retry delay, quota reason (including quotaId), and whether daily quota ran out."""
    retry_after: float | None = None
    raw_retry = response.headers.get("Retry-After")
    if raw_retry:
        stripped = raw_retry.strip()
        if stripped.isdigit():
            retry_after = float(int(stripped))

    try:
        payload = response.json()
    except ValueError:
        return retry_after, None, False

    if not isinstance(payload, dict):
        return retry_after, None, False
    error = payload.get("error")
    if not isinstance(error, dict):
        return retry_after, None, False

    quota_ids: list[str] = []
    details = error.get("details")
    if isinstance(details, list):
        for detail in details:
            if not isinstance(detail, dict):
                continue
            raw_delay = detail.get("retryDelay")
            if retry_after is None and isinstance(raw_delay, str):
                match = _RETRY_DELAY_RE.match(raw_delay.strip())
                if match:
                    retry_after = float(match.group(1))
            violations = detail.get("violations")
            if isinstance(violations, list):
                for violation in violations:
                    if isinstance(violation, dict):
                        qid = violation.get("quotaId")
                        if isinstance(qid, str) and qid.strip():
                            quota_ids.append(qid.strip())

    raw_msg = error.get("message")
    msg_summary = (
        " ".join(raw_msg.split())[:200]
        if isinstance(raw_msg, str) and raw_msg.strip()
        else None
    )
    is_daily_quota = any("perday" in qid.lower() for qid in quota_ids) or (
        msg_summary is not None and "per day" in msg_summary.lower()
    )

    if quota_ids and msg_summary:
        reason_text: str | None = f"[{', '.join(quota_ids)}] {msg_summary}"
    elif quota_ids:
        reason_text = f"[{', '.join(quota_ids)}]"
    else:
        reason_text = msg_summary

    return retry_after, reason_text, is_daily_quota
