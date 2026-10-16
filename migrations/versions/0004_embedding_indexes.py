"""Optional generation-bound embedding index and packed vectors."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("embedding_indexes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("paper_id", sa.Uuid(), sa.ForeignKey("papers.id"), nullable=False),
        sa.Column("generation_id", sa.Uuid(), sa.ForeignKey("generations.id"), nullable=False),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("jobs.id"), nullable=False, unique=True),
        sa.Column("model_id", sa.String(100), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("generation_id", "model_id", "dimensions"))
    op.create_index("ix_embedding_indexes_paper_id", "embedding_indexes", ["paper_id"])
    op.create_index("ix_embedding_indexes_generation_id", "embedding_indexes", ["generation_id"])
    op.create_table("embedding_vectors",
        sa.Column("index_id", sa.Uuid(), sa.ForeignKey("embedding_indexes.id"), primary_key=True),
        sa.Column("chunk_id", sa.Uuid(), sa.ForeignKey("chunks.id"), primary_key=True),
        sa.Column("vector", sa.LargeBinary(), nullable=False))


def downgrade():
    op.drop_table("embedding_vectors")
    op.drop_index("ix_embedding_indexes_generation_id", table_name="embedding_indexes")
    op.drop_index("ix_embedding_indexes_paper_id", table_name="embedding_indexes")
    op.drop_table("embedding_indexes")
