"""Add visibility column to eval_suites for shared evaluation suites."""

import sqlalchemy as sa
from alembic import op

revision = "20261130_0019"
down_revision = "20261128_0018"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("eval_suites"):
        cols = {c["name"] for c in inspector.get_columns("eval_suites")}
        if "visibility" not in cols:
            op.add_column(
                "eval_suites",
                sa.Column(
                    "visibility",
                    sa.String(16),
                    nullable=False,
                    server_default="project",
                ),
            )
            op.create_index(
                "ix_eval_suites_visibility", "eval_suites", ["visibility"]
            )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("eval_suites"):
        indexes = {idx["name"] for idx in inspector.get_indexes("eval_suites")}
        if "ix_eval_suites_visibility" in indexes:
            op.drop_index("ix_eval_suites_visibility", table_name="eval_suites")
        cols = {c["name"] for c in inspector.get_columns("eval_suites")}
        if "visibility" in cols:
            op.drop_column("eval_suites", "visibility")
