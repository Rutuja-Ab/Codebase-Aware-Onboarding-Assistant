"""Add conversations, onboarding_guides, messages, citations, and feedback tables.

Revision ID: 0004_conversations_and_qa
Revises: 0003_usage_counters
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_conversations_and_qa"
down_revision: str | Sequence[str] | None = "0003_usage_counters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("repo_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(user_id IS NOT NULL AND session_id IS NULL) OR "
            "(user_id IS NULL AND session_id IS NOT NULL)",
            name=op.f("ck_conversations_owner_xor"),
        ),
        sa.ForeignKeyConstraint(
            ["repo_id"],
            ["repositories.id"],
            name=op.f("fk_conversations_repo_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_conversations_session_id_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_conversations_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
    )
    op.create_index(
        "convs_by_user",
        "conversations",
        ["repo_id", "user_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "convs_by_session",
        "conversations",
        ["session_id", sa.text("created_at DESC")],
        postgresql_where=sa.text("session_id IS NOT NULL"),
    )

    op.create_table(
        "onboarding_guides",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("repo_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("indexed_sha", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "content_md",
            sa.Text(),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "version >= 1",
            name=op.f("ck_onboarding_guides_version_positive"),
        ),
        sa.CheckConstraint(
            "indexed_sha ~ '^[0-9a-f]{40}$'",
            name=op.f("ck_onboarding_guides_indexed_sha_hex"),
        ),
        sa.CheckConstraint(
            "status IN ('generating', 'complete')",
            name=op.f("ck_onboarding_guides_status"),
        ),
        sa.ForeignKeyConstraint(
            ["repo_id"],
            ["repositories.id"],
            name=op.f("fk_onboarding_guides_repo_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_onboarding_guides")),
    )
    op.create_index(
        "guides_repo_version_uk",
        "onboarding_guides",
        ["repo_id", "version"],
        unique=True,
    )

    op.create_table(
        "messages",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            server_default=sa.text("'complete'"),
            nullable=False,
        ),
        sa.Column(
            "partially_unsupported",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("first_token_ms", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("retrieval_trace", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('user', 'assistant')",
            name=op.f("ck_messages_role"),
        ),
        sa.CheckConstraint(
            "char_length(content) <= 50000",
            name=op.f("ck_messages_content_max_length"),
        ),
        sa.CheckConstraint(
            "status IN ('complete', 'incomplete')",
            name=op.f("ck_messages_status"),
        ),
        sa.CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0",
            name=op.f("ck_messages_input_tokens_nonneg"),
        ),
        sa.CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0",
            name=op.f("ck_messages_output_tokens_nonneg"),
        ),
        sa.CheckConstraint(
            "first_token_ms IS NULL OR first_token_ms >= 0",
            name=op.f("ck_messages_first_token_ms_nonneg"),
        ),
        sa.CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name=op.f("ck_messages_latency_ms_nonneg"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_messages_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
    )
    op.create_index("messages_by_conv", "messages", ["conversation_id", "created_at"])

    op.create_table(
        "citations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("guide_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("commit_sha", sa.Text(), nullable=True),
        sa.Column("issue_number", sa.Integer(), nullable=True),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "(message_id IS NOT NULL AND guide_id IS NULL) OR "
            "(message_id IS NULL AND guide_id IS NOT NULL)",
            name=op.f("ck_citations_parent_xor"),
        ),
        sa.CheckConstraint("ordinal >= 1", name=op.f("ck_citations_ordinal_positive")),
        sa.CheckConstraint(
            "source_type IN ('code', 'doc', 'commit', 'issue', 'pr')",
            name=op.f("ck_citations_source_type"),
        ),
        sa.CheckConstraint(
            "(start_line IS NULL AND end_line IS NULL) OR "
            "(start_line IS NOT NULL AND end_line IS NOT NULL "
            "AND start_line >= 1 AND start_line <= end_line)",
            name=op.f("ck_citations_line_range_valid"),
        ),
        sa.CheckConstraint(
            "commit_sha IS NULL OR commit_sha ~ '^[0-9a-f]{40}$'",
            name=op.f("ck_citations_commit_sha_hex"),
        ),
        sa.CheckConstraint(
            "char_length(snippet) <= 50000",
            name=op.f("ck_citations_snippet_max_length"),
        ),
        sa.CheckConstraint(
            "source_type NOT IN ('code', 'doc') OR "
            "(file_path IS NOT NULL AND start_line IS NOT NULL AND end_line IS NOT NULL)",
            name=op.f("ck_citations_code_doc_requires_file_lines"),
        ),
        sa.CheckConstraint(
            "source_type <> 'commit' OR commit_sha IS NOT NULL",
            name=op.f("ck_citations_commit_requires_sha"),
        ),
        sa.CheckConstraint(
            "source_type NOT IN ('issue', 'pr') OR issue_number IS NOT NULL",
            name=op.f("ck_citations_issue_pr_requires_number"),
        ),
        sa.ForeignKeyConstraint(
            ["guide_id"],
            ["onboarding_guides.id"],
            name=op.f("fk_citations_guide_id_onboarding_guides"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_citations_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_citations")),
    )
    op.create_index(
        "citations_msg_ordinal_uk",
        "citations",
        ["message_id", "ordinal"],
        unique=True,
        postgresql_where=sa.text("message_id IS NOT NULL"),
    )
    op.create_index(
        "citations_guide_ordinal_uk",
        "citations",
        ["guide_id", "ordinal"],
        unique=True,
        postgresql_where=sa.text("guide_id IS NOT NULL"),
    )
    op.create_index(
        "citations_by_message",
        "citations",
        ["message_id"],
        postgresql_where=sa.text("message_id IS NOT NULL"),
    )
    op.create_index(
        "citations_by_guide",
        "citations",
        ["guide_id"],
        postgresql_where=sa.text("guide_id IS NOT NULL"),
    )

    op.create_table(
        "feedback",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rating", sa.Text(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "rating IN ('helpful', 'not_helpful')",
            name=op.f("ck_feedback_rating"),
        ),
        sa.CheckConstraint(
            "comment IS NULL OR char_length(comment) <= 2000",
            name=op.f("ck_feedback_comment_max_length"),
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_feedback_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback")),
    )
    op.create_index("feedback_message_uk", "feedback", ["message_id"], unique=True)


def downgrade() -> None:
    op.drop_index("feedback_message_uk", table_name="feedback")
    op.drop_table("feedback")

    op.drop_index("citations_by_guide", table_name="citations")
    op.drop_index("citations_by_message", table_name="citations")
    op.drop_index("citations_guide_ordinal_uk", table_name="citations")
    op.drop_index("citations_msg_ordinal_uk", table_name="citations")
    op.drop_table("citations")

    op.drop_index("messages_by_conv", table_name="messages")
    op.drop_table("messages")

    op.drop_index("guides_repo_version_uk", table_name="onboarding_guides")
    op.drop_table("onboarding_guides")

    op.drop_index("convs_by_session", table_name="conversations")
    op.drop_index("convs_by_user", table_name="conversations")
    op.drop_table("conversations")
