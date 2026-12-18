"""Allow global subject_type in usage_counters for demo-wide daily caps (DATABASE §3.12).

Revision ID: 0006_global_usage_subject
Revises: 0005_job_guide_fk
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_global_usage_subject"
down_revision: str | Sequence[str] | None = "0005_job_guide_fk"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_usage_counters_subject_type"),
        "usage_counters",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_usage_counters_subject_type"),
        "usage_counters",
        "subject_type IN ('user', 'ip', 'global')",
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM usage_counters WHERE subject_type = 'global'"))
    op.drop_constraint(
        op.f("ck_usage_counters_subject_type"),
        "usage_counters",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_usage_counters_subject_type"),
        "usage_counters",
        "subject_type IN ('user', 'ip')",
    )
