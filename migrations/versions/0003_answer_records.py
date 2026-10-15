"""Store generated answers and one feedback record per answer."""

import fastapi_users_db_sqlalchemy.generics
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("answer_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", fastapi_users_db_sqlalchemy.generics.GUID(),
                  sa.ForeignKey("user.id"), nullable=False),
        sa.Column("paper_id", sa.Uuid(), sa.ForeignKey("papers.id"), nullable=False),
        sa.Column("generation_id", sa.Uuid(), sa.ForeignKey("generations.id"), nullable=False),
        sa.Column("question", sa.String(500), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("retrieval_mode", sa.String(50), nullable=False),
        sa.Column("model_id", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_answer_records_owner_id", "answer_records", ["owner_id"])
    op.create_index("ix_answer_records_paper_id", "answer_records", ["paper_id"])
    op.create_index("ix_answer_records_generation_id", "answer_records", ["generation_id"])
    op.create_table("answer_feedback",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("answer_id", sa.Uuid(), sa.ForeignKey("answer_records.id"),
                  nullable=False, unique=True),
        sa.Column("owner_id", fastapi_users_db_sqlalchemy.generics.GUID(),
                  sa.ForeignKey("user.id"), nullable=False),
        sa.Column("verdict", sa.String(20), nullable=False),
        sa.Column("issue", sa.String(30), nullable=True),
        sa.Column("comment", sa.String(1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_answer_feedback_owner_id", "answer_feedback", ["owner_id"])


def downgrade():
    op.drop_index("ix_answer_feedback_owner_id", table_name="answer_feedback")
    op.drop_table("answer_feedback")
    op.drop_index("ix_answer_records_generation_id", table_name="answer_records")
    op.drop_index("ix_answer_records_paper_id", table_name="answer_records")
    op.drop_index("ix_answer_records_owner_id", table_name="answer_records")
    op.drop_table("answer_records")
