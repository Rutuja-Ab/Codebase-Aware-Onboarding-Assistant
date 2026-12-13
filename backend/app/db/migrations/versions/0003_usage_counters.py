"""Add usage_counters table for Phase 11 daily business quotas.

Revision ID: 0003_usage_counters
Revises: 0002_auth_sessions_and_tokens
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_usage_counters"
down_revision: str | Sequence[str] | None = "0002_auth_sessions_and_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "usage_counters",
        sa.Column("subject_type", sa.Text(), nullable=False),
        sa.Column("subject_id", sa.Text(), nullable=False),
        sa.Column("limit_type", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "subject_type IN ('user', 'ip')",
            name=op.f("ck_usage_counters_subject_type"),
        ),
        sa.CheckConstraint(
            "limit_type IN ('question', 'guide')",
            name=op.f("ck_usage_counters_limit_type"),
        ),
        sa.CheckConstraint(
            "count >= 0",
            name=op.f("ck_usage_counters_count_nonneg"),
        ),
        sa.PrimaryKeyConstraint(
            "subject_type",
            "subject_id",
            "limit_type",
            "day",
            name=op.f("pk_usage_counters"),
        ),
    )


def downgrade() -> None:
    op.drop_table("usage_counters")
