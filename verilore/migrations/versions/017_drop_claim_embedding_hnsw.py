"""Migration 017: drop the HNSW index over cached claim vectors.

`idx_claim_embeddings_hnsw` (migration 012) served one reader: the optional
conflict hint `remember` gives when the model is loaded and the corpus holds more
than a thousand vectors. Recall, `brief` and `check` never read it; they score
every claim in Python.

It cost every write. Measured on PostgreSQL 16 / pgvector 0.6.0, rewriting the
6,000 cached vectors of one corpus in a table of 44,500:

    with the index     8,231 ms
    without it           581 ms

and a fresh 25,000-claim sync spent 62 of its 107 seconds keeping the graph up
to date.

It also answered the hint badly. The index is global, so its candidates come
from every corpus and the corpus filter lands afterwards: at 25,000 vectors it
returned 29 of the 40 neighbours asked for. The exact scan the hint now uses
returns all 40, in 32 ms.

The table holds no authority -- every row is re-derivable from `memory_claims`
-- so dropping the index changes no answer. Downgrade recreates it exactly as
012 did.
"""

from alembic import op

revision = "017_drop_claim_embedding_hnsw"
down_revision = "016_hoist_scope_initplan"
branch_labels = None
depends_on = None

#: As in 012, for the downgrade.
_HNSW = "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_claim_embeddings_hnsw")


def downgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_claim_embeddings_hnsw "
        f"ON memory_claim_embeddings {_HNSW} WHERE embedding IS NOT NULL"
    )
    # No colon in the text: `op.execute` binds `:name` anywhere it appears.
    op.execute(
        "COMMENT ON INDEX idx_claim_embeddings_hnsw IS "
        "'Nearest-neighbour lookup for the remember conflict hint. Holds no "
        "authority; every row is re-derivable from the memory_claims table.'"
    )
