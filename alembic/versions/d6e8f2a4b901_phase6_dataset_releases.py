"""Phase 6 immutable versioned dataset release archives.

Revision ID: d6e8f2a4b901
Revises: c2d5a7e91f30
"""
import sqlalchemy as sa

from alembic import op

revision = "d6e8f2a4b901"
down_revision = "c2d5a7e91f30"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dataset_releases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("release_id", sa.String(80), nullable=False),
        sa.Column("dataset_name", sa.String(120), nullable=False),
        sa.Column("dataset_version", sa.String(32), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False),
        sa.Column("imported_by_user_id", sa.String(36), nullable=False),
        sa.Column("source_exported_at", sa.String(40)),
        sa.Column("source_exported_by", sa.String(80)),
        sa.Column("manifest_json", sa.Text(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("release_id", name="uq_dataset_release_external_id"),
        sa.CheckConstraint("schema_version > 0", name="ck_dataset_release_schema_version"),
        sa.CheckConstraint("record_count >= 0", name="ck_dataset_release_record_count"),
        sa.CheckConstraint("length(content_sha256) = 64", name="ck_dataset_release_sha256_length"),
        sa.ForeignKeyConstraint(["imported_by_user_id"], ["users.id"], ondelete="RESTRICT"),
    )
    op.create_table(
        "dataset_release_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("release_id", sa.String(36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("record_type", sa.String(40), nullable=False),
        sa.Column("record_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("release_id", "ordinal", name="uq_dataset_release_record_ordinal"),
        sa.CheckConstraint("ordinal > 0", name="ck_dataset_release_record_ordinal"),
        sa.CheckConstraint("record_type IN ('reviewer_identity', 'project_settings', 'trace_revision')", name="ck_dataset_release_record_type"),
        sa.ForeignKeyConstraint(["release_id"], ["dataset_releases.id"], ondelete="RESTRICT"),
    )
    op.create_index("ix_dataset_release_records_release", "dataset_release_records", ["release_id", "ordinal"])
    if op.get_bind().dialect.name == "sqlite":
        op.execute("""CREATE TRIGGER trg_dataset_releases_no_update BEFORE UPDATE ON dataset_releases BEGIN SELECT RAISE(ABORT, 'dataset releases are immutable'); END""")
        op.execute("""CREATE TRIGGER trg_dataset_releases_no_delete BEFORE DELETE ON dataset_releases BEGIN SELECT RAISE(ABORT, 'dataset releases are immutable'); END""")
        op.execute("""CREATE TRIGGER trg_dataset_release_records_no_update BEFORE UPDATE ON dataset_release_records BEGIN SELECT RAISE(ABORT, 'dataset release records are immutable'); END""")
        op.execute("""CREATE TRIGGER trg_dataset_release_records_no_delete BEFORE DELETE ON dataset_release_records BEGIN SELECT RAISE(ABORT, 'dataset release records are immutable'); END""")


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT COUNT(*) FROM dataset_releases")).scalar_one():
        raise RuntimeError("Phase 6 downgrade is blocked while dataset releases exist; export and intentionally remove archival data before downgrading.")
    if bind.dialect.name == "sqlite":
        for name in ("trg_dataset_release_records_no_delete", "trg_dataset_release_records_no_update", "trg_dataset_releases_no_delete", "trg_dataset_releases_no_update"):
            op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index("ix_dataset_release_records_release", table_name="dataset_release_records")
    op.drop_table("dataset_release_records")
    op.drop_table("dataset_releases")
