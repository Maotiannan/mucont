"""Enforce PI ORDER NO identity and preserve formal generation history."""

import hashlib
import json
from collections.abc import Sequence
from copy import deepcopy
from uuid import uuid4

import sqlalchemy as sa
from alembic import op


revision: str = "20260903_0054"
down_revision: str | Sequence[str] | None = "20260826_0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNIQUE_INDEX = "uq_business_pi_records_normalized_order_no"
BLANK_ORDER_NO_PLACEHOLDER = "未填写 ORDER NO"
PI_LINE_LOCK_FIELDS = ("locked", "locked_reason", "price_editable", "price_locked_reason")


def _assert_no_duplicate_order_numbers() -> None:
    if op.get_context().as_sql:
        return
    duplicates = op.get_bind().execute(
        sa.text(
            """
            SELECT upper(trim(order_no)) AS normalized_order_no, COUNT(*) AS duplicate_count
            FROM business_pi_records
            WHERE trim(order_no) <> ''
              AND trim(order_no) <> :blank_placeholder
            GROUP BY upper(trim(order_no))
            HAVING COUNT(*) > 1
            ORDER BY upper(trim(order_no))
            """
        ),
        {"blank_placeholder": BLANK_ORDER_NO_PLACEHOLDER},
    ).mappings().all()
    if duplicates:
        details = ", ".join(
            f"{row['normalized_order_no']} ({row['duplicate_count']})" for row in duplicates
        )
        raise RuntimeError(f"PI ORDER NO 存在重复，迁移已停止，请先人工确认并清理：{details}")


def _backfill_current_generations() -> None:
    if op.get_context().as_sql:
        return
    connection = op.get_bind()
    required_columns = {
        "id",
        "order_no",
        "pi_payload",
        "snapshot",
        "generated_files",
        "created_by_account_id",
        "updated_at",
    }
    existing_columns = {
        column["name"]
        for column in sa.inspect(connection).get_columns("business_pi_records")
    }
    if not required_columns.issubset(existing_columns):
        return

    records = sa.table(
        "business_pi_records",
        sa.column("id", sa.String(length=64)),
        sa.column("order_no", sa.String(length=128)),
        sa.column("pi_payload", sa.JSON()),
        sa.column("snapshot", sa.JSON()),
        sa.column("generated_files", sa.JSON()),
        sa.column("created_by_account_id", sa.String(length=64)),
        sa.column("updated_at", sa.DateTime()),
    )
    history = sa.table(
        "business_pi_generation_versions",
        sa.column("id", sa.String(length=36)),
        sa.column("pi_id", sa.String(length=64)),
        sa.column("order_no", sa.String(length=128)),
        sa.column("source_content_hash", sa.String(length=64)),
        sa.column("pi_payload", sa.JSON()),
        sa.column("snapshot", sa.JSON()),
        sa.column("generated_files", sa.JSON()),
        sa.column("created_by_account_id", sa.String(length=64)),
        sa.column("generated_at", sa.DateTime()),
    )
    rows = connection.execute(
        sa.select(
            records.c.id,
            records.c.order_no,
            records.c.pi_payload,
            records.c.snapshot,
            records.c.generated_files,
            records.c.created_by_account_id,
            records.c.updated_at,
        )
    ).mappings()
    for row in rows:
        generated_files = _json_value(row["generated_files"], fallback=[])
        if not isinstance(generated_files, list) or not generated_files:
            continue
        pi_payload = _json_value(row["pi_payload"], fallback={})
        snapshot = _json_value(row["snapshot"], fallback={})
        if not isinstance(pi_payload, dict) or not isinstance(snapshot, dict):
            raise RuntimeError(f"PI {row['id']} 的当前生成内容不是有效对象，迁移已停止")
        source_content_hash = _generation_source_hash(
            pi_id=str(row["id"]),
            pi_payload=pi_payload,
            generated_files=generated_files,
        )
        connection.execute(
            history.insert().values(
                id=str(uuid4()),
                pi_id=row["id"],
                order_no=str(row["order_no"] or "").strip(),
                source_content_hash=source_content_hash,
                pi_payload=pi_payload,
                snapshot=snapshot,
                generated_files=generated_files,
                created_by_account_id=row["created_by_account_id"],
                generated_at=row["updated_at"],
            )
        )


def _generation_source_hash(
    *,
    pi_id: str,
    pi_payload: dict[str, object],
    generated_files: list[object],
) -> str:
    stored_hashes = {
        str(file.get("source_content_hash") or "").strip().lower()
        for file in generated_files
        if isinstance(file, dict) and file.get("source_content_hash")
    }
    invalid_hashes = {
        value
        for value in stored_hashes
        if len(value) != 64 or any(character not in "0123456789abcdef" for character in value)
    }
    if invalid_hashes or len(stored_hashes) > 1:
        raise RuntimeError(f"PI {pi_id} 的当前生成文件内容摘要不一致，迁移已停止")
    if stored_hashes:
        return next(iter(stored_hashes))
    return _canonical_pi_content_hash(pi_payload)


def _canonical_pi_content_hash(pi_payload: dict[str, object]) -> str:
    payload = deepcopy(pi_payload)
    _remove_line_lock_fields(payload)
    payload.pop("detail_remark", None)
    customer = payload.get("customer")
    if isinstance(customer, dict):
        customer.pop("muledger_customer_id", None)
        customer.pop("muledgerCustomerId", None)
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _remove_line_lock_fields(payload: dict[str, object]) -> None:
    for key in ("lines", "items"):
        lines = payload.get(key)
        if not isinstance(lines, list):
            continue
        for line in lines:
            if isinstance(line, dict):
                for field in PI_LINE_LOCK_FIELDS:
                    line.pop(field, None)
    for key in ("source_pi", "pi"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            _remove_line_lock_fields(nested)


def _json_value(value: object, *, fallback: object) -> object:
    if value is None:
        return deepcopy(fallback)
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise RuntimeError("PI 历史 JSON 数据无效，迁移已停止") from exc
    return deepcopy(value)


def upgrade() -> None:
    _assert_no_duplicate_order_numbers()
    predicate = sa.text(
        "trim(order_no) <> '' AND trim(order_no) <> '未填写 ORDER NO'"
    )
    op.create_index(
        UNIQUE_INDEX,
        "business_pi_records",
        [sa.text("upper(trim(order_no))")],
        unique=True,
        postgresql_where=predicate,
        sqlite_where=predicate,
    )
    op.create_table(
        "business_pi_generation_versions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("pi_id", sa.String(length=64), nullable=False),
        sa.Column("order_no", sa.String(length=128), nullable=False),
        sa.Column("source_content_hash", sa.String(length=64), nullable=False),
        sa.Column("pi_payload", sa.JSON(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("generated_files", sa.JSON(), nullable=False),
        sa.Column("created_by_account_id", sa.String(length=64), nullable=True),
        sa.Column("generated_at", sa.DateTime(), nullable=False),
    )
    for column in (
        "pi_id",
        "order_no",
        "source_content_hash",
        "created_by_account_id",
        "generated_at",
    ):
        op.create_index(
            f"ix_business_pi_generation_versions_{column}",
            "business_pi_generation_versions",
            [column],
        )
    _backfill_current_generations()


def downgrade() -> None:
    for column in reversed(
        (
            "pi_id",
            "order_no",
            "source_content_hash",
            "created_by_account_id",
            "generated_at",
        )
    ):
        op.drop_index(
            f"ix_business_pi_generation_versions_{column}",
            table_name="business_pi_generation_versions",
        )
    op.drop_table("business_pi_generation_versions")
    op.drop_index(UNIQUE_INDEX, table_name="business_pi_records")
