"""Add guide_id FK and type check constraint to jobs table (DATABASE §3.5).

Revision ID: 0005_job_guide_fk
Revises: 0004_conversations_and_qa
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_job_guide_fk"
down_revision: str | Sequence[str] | None = "0004_conversations_and_qa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("guide_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_jobs_guide_id_onboarding_guides"),
        "jobs",
        "onboarding_guides",
        ["guide_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        op.f("ck_jobs_guide_id_requires_guide_type"),
        "jobs",
        "guide_id IS NULL OR type = 'guide'",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_jobs_guide_id_requires_guide_type"),
        "jobs",
        type_="check",
    )
    op.drop_constraint(
        op.f("fk_jobs_guide_id_onboarding_guides"),
        "jobs",
        type_="foreignkey",
    )
    op.drop_column("jobs", "guide_id")
