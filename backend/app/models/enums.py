"""Single-source-of-truth enumerations matching DATABASE §3 CHECK constraints."""

from enum import StrEnum


class ChunkingStrategy(StrEnum):
    """Repository chunking strategy (DATABASE §3.4)."""

    AST = "ast"
    NAIVE = "naive"


class RepoStatus(StrEnum):
    """Repository indexing lifecycle status (DATABASE §3.4)."""

    QUEUED = "queued"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class JobType(StrEnum):
    """Background job types (DATABASE §3.5)."""

    INDEX_FULL = "index_full"
    INDEX_INCREMENTAL = "index_incremental"
    GUIDE = "guide"


class JobStatus(StrEnum):
    """Background job execution status (DATABASE §3.5)."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobStage(StrEnum):
    """Current pipeline stage of a job (DATABASE §3.5)."""

    FETCH = "fetch"
    CHUNK = "chunk"
    EMBED = "embed"
    PUBLISH = "publish"
    GUIDE = "guide"


class ChunkState(StrEnum):
    """Visibility state for staged-then-published chunks (DATABASE §3.6)."""

    STAGED = "staged"
    PUBLISHED = "published"


class SourceType(StrEnum):
    """Origin kind of a chunk (DATABASE §3.6)."""

    CODE = "code"
    DOC = "doc"
    COMMIT = "commit"
    ISSUE = "issue"
    PR = "pr"


class ChunkingMethod(StrEnum):
    """Method used to produce a chunk (DATABASE §3.6)."""

    AST = "ast"
    FALLBACK = "fallback"
    HEADING = "heading"
    RECORD = "record"
    NAIVE = "naive"


class ItemState(StrEnum):
    """GitHub issue or PR state stored on issue/pr chunks (DATABASE §3.6)."""

    OPEN = "open"
    CLOSED = "closed"
    MERGED = "merged"


class UsageSubjectType(StrEnum):
    """Caller identity category for usage_counters (DATABASE §3.12)."""

    USER = "user"
    IP = "ip"
    GLOBAL = "global"


class UsageLimitType(StrEnum):
    """Daily metered quota kind for usage_counters (DATABASE §3.12)."""

    QUESTION = "question"
    GUIDE = "guide"


class MessageRole(StrEnum):
    """Speaker role in a conversation message (DATABASE §3.8)."""

    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(StrEnum):
    """Completion state of a message (DATABASE §3.8)."""

    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


class FeedbackRating(StrEnum):
    """Thumbs up/down feedback on an assistant message (DATABASE §3.10)."""

    HELPFUL = "helpful"
    NOT_HELPFUL = "not_helpful"


class GuideStatus(StrEnum):
    """Generation status of an onboarding guide (DATABASE §3.11)."""

    GENERATING = "generating"
    COMPLETE = "complete"
