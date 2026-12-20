"""Install read-only purchase catalog functions; no projection/backfill or data rewrite."""
from pathlib import Path
from hashlib import sha256

from alembic import op
from sqlalchemy import text

revision = "20261102_0059"
down_revision = "20261031_0058"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    # Frozen historical input; future query changes require a new migration.
    sql = Path(__file__).with_suffix(".sql").read_bytes()
    if sha256(sql).hexdigest() != "123d617c6c602d8b4b822295d55b6b8fb388af9684b44cf06a71b8080143bd9d":
        raise RuntimeError("0059 migration SQL identity changed")
    op.get_bind().execute(text(sql.decode()))


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    for name in ("mucont_purchase_display", "mucont_purchase_summary", "mucont_attachment_lines_json", "mucont_attachment_lines",
                 "mucont_requirements", "mucont_epoch", "mucont_edited", "mucont_text", "mucont_lookup",
                 "mucont_first", "mucont_casefold", "mucont_trim"):
        # Names are fixed migration identifiers, never user input. Resolve the
        # full typed signature to drop only functions in the current schema.
        signatures = op.get_bind().exec_driver_sql(
            "SELECT oid::regprocedure::text FROM pg_proc WHERE proname = %s "
            "AND pronamespace = current_schema()::regnamespace", (name,)).scalars().all()
        for signature in signatures:
            op.get_bind().exec_driver_sql("DROP FUNCTION " + signature)
