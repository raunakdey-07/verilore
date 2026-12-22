"""Migration 018: what the last sync found in a file that had not changed.

A sync of a folder in which nothing changed asked the database eleven questions
for every file, and read every file's claims again, to report that nothing had
changed: 6.3 seconds for 625 files and 25,000 lines.

These columns hold what that work reported, and a digest of everything it
depended on. The next sync compares the digest and repeats the report.

They hold no authority. Nothing reads them but a sync, and an empty one costs a
sync the time it used to take.
"""

from alembic import op

revision = "018_sync_record"
down_revision = "017_drop_claim_embedding_hnsw"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE ingestion_manifest "
        "ADD COLUMN IF NOT EXISTS sync_digest CHAR(64), "
        "ADD COLUMN IF NOT EXISTS sync_version_id CHAR(64), "
        "ADD COLUMN IF NOT EXISTS sync_report JSONB"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE ingestion_manifest "
        "DROP COLUMN IF EXISTS sync_report, "
        "DROP COLUMN IF EXISTS sync_version_id, "
        "DROP COLUMN IF EXISTS sync_digest"
    )
