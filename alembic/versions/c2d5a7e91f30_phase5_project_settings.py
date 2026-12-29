"""Phase 5 candidate reviewer designation.

Revision ID: c2d5a7e91f30
Revises: b91d6f3a2c10
"""
import sqlalchemy as sa

from alembic import op

revision = "c2d5a7e91f30"
down_revision = "b91d6f3a2c10"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "project_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("candidate_reviewer_user_id", sa.String(length=36), nullable=True),
        sa.Column("updated_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_project_settings_singleton"),
        sa.ForeignKeyConstraint(["candidate_reviewer_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="RESTRICT"),
    )


def downgrade():
    op.drop_table("project_settings")
