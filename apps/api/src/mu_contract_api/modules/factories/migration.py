"""0066 -> 0067. Build a deterministic, private plan. Only its summary may leave the process."""

import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime

import sqlalchemy as sa

from .identity import PLACEHOLDER_FACTORY_SHORT_NAMES, name_key

KIND = "factory_profiles"


def _tables(conn):
    metadata = sa.MetaData()
    return [
        sa.Table(n, metadata, autoload_with=conn, resolve_fks=False)
        for n in (
            "accounts",
            "factory_profiles",
            "purchase_order_lines",
            "business_ownership",
            "audit_logs",
        )
    ]


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _plan(conn, tables):
    accounts, profiles, lines, owners, audit = tables
    users = {
        r.id: r
        for r in conn.execute(
            sa.select(
                accounts.c.id,
                accounts.c.internal_role,
                accounts.c.hierarchy_level,
                accounts.c.is_active,
                accounts.c.muledger_user_id,
            ).where(accounts.c.account_kind == "INTERNAL")
        )
    }
    roots = [
        u.id
        for u in users.values()
        if u.internal_role == "ROOT_ADMIN"
        and u.hierarchy_level == 1
        and u.is_active
        and u.muledger_user_id
    ]
    counts = Counter()

    def admin():
        if len(roots) != 1:
            raise RuntimeError("factory migration requires exactly one verified root administrator")
        return roots[0]

    if conn.scalar(sa.select(owners.c.object_id).where(owners.c.kind == KIND).limit(1)):
        raise RuntimeError("factory ownership already present")
    evidence = defaultdict(set)
    for row in conn.execute(
        sa.select(audit.c.object_id, audit.c.actor_account_id, audit.c.metadata).where(
            audit.c.object_type == "factory", audit.c.action == "factory.auto_created"
        )
    ):
        if (
            row.actor_account_id in users
            and (row.metadata or {}).get("source") == "purchase_factory_identity"
        ):
            evidence[row.object_id].add(row.actor_account_id)
    aliases = defaultdict(set)
    existing = []
    for p in conn.execute(
        sa.select(
            profiles.c.id, profiles.c.short_name, profiles.c.full_name, profiles.c.status
        ).order_by(profiles.c.id)
    ):
        proved = len(evidence[p.id]) == 1
        creator = next(iter(evidence[p.id])) if proved else admin()
        counts["verified" if proved else "admin_fallback"] += 1
        existing.append((p.id, creator, not proved, p.status, p.short_name, p.full_name))
        if p.status != "deleted":
            for key in {name_key(p.short_name), name_key(p.full_name)} - {""}:
                aliases[key].add((p.id, p.status))
    skipped = {name_key(n) for n in PLACEHOLDER_FACTORY_SHORT_NAMES}
    bindings = []
    unresolved = []
    new = {}
    query = (
        sa.select(lines.c.id, lines.c.row_version, lines.c.snapshot, owners.c.owner_id)
        .select_from(
            lines.outerjoin(
                owners,
                (owners.c.object_id == lines.c.id) & (owners.c.kind == "purchase_order_lines"),
            )
        )
        .where(sa.or_(lines.c.factory_profile_id.is_(None), lines.c.factory_profile_id == ""))
        .order_by(lines.c.id)
    )
    for line in conn.execute(query):
        snapshot = line.snapshot or {}
        # A mutable product default, old file or a nested customer field is not purchase evidence.
        name = snapshot.get("factory", snapshot.get("production_factory"))
        name = name.strip() if isinstance(name, str) else ""
        key = name_key(name)
        matches = aliases.get(key, set())
        reason = None
        if key in skipped or len(name) > 255:
            reason = "no_explicit_name"
        elif len(matches) > 1:
            reason = "ambiguous"
        elif matches:
            target, status = next(iter(matches))
            if status != "active":
                reason = "inactive"
        else:
            target = "factory-" + _digest(["0067", key])[:24]
            entry = new.setdefault(target, [name, set()])
            entry[1].add(line.owner_id)
        if reason:
            counts[reason] += 1
            unresolved.append((line.id, reason, line.row_version, _digest(snapshot)))
            continue
        bindings.append((line.id, line.row_version, target, name, snapshot))
    created = []
    for fid, (name, owner_ids) in sorted(new.items()):
        # A purchase owner can manage a new private stub but is not its historical creator.
        owner = next(iter(owner_ids)) if len(owner_ids) == 1 else None
        created.append((fid, name, admin(), owner if owner in users else admin()))
    counts.update(
        {
            "existing": len(existing),
            "created": len(created),
            "bound": len(bindings),
            "unresolved": len(unresolved),
        }
    )
    result = {"counts": dict(counts), "digest": _digest([existing, created, bindings, unresolved])}
    return result, existing, created, bindings


def plan(conn):
    return _plan(conn, _tables(conn))[0]


def apply(conn, expected):
    tables = _tables(conn)
    _, profiles, lines, owners, audit = tables
    result, existing, created, bindings = _plan(conn, tables)
    if not existing and not created and not bindings:
        return result
    if result["digest"] != expected:
        raise RuntimeError("factory migration preview missing or changed")
    now = datetime.now(UTC).isoformat()
    ownership = []
    for fid, creator, backfilled, *_ in existing:
        conn.execute(
            profiles.update()
            .where(profiles.c.id == fid)
            .values(created_by_account_id=creator, creator_backfilled=backfilled, share_scope="ALL")
        )
        ownership.append({"kind": KIND, "object_id": fid, "owner_id": creator, "revision": 1})
    for fid, name, creator, owner in created:
        conn.execute(
            profiles.insert().values(
                id=fid,
                short_name=name,
                created_by_account_id=creator,
                creator_backfilled=True,
                share_scope="OWNER_UP",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        ownership.append({"kind": KIND, "object_id": fid, "owner_id": owner, "revision": 1})
    if ownership:
        conn.execute(owners.insert(), ownership)
    for line_id, version, target, name, snapshot in bindings:
        updated = conn.execute(
            lines.update()
            .where(
                lines.c.id == line_id,
                lines.c.row_version == version,
                sa.or_(lines.c.factory_profile_id.is_(None), lines.c.factory_profile_id == ""),
            )
            .values(
                factory_profile_id=target,
                row_version=version + 1,
                snapshot={**snapshot, "__factory_binding_name__": name},
            )
        )
        if updated.rowcount != 1:
            raise RuntimeError("purchase line changed during factory migration")
    conn.execute(
        audit.insert().values(
            id="factory-migration-0067",
            object_type=KIND,
            object_id="0067",
            action="factory.migration.0067",
            metadata=result,
            created_at=now,
            correlation_id=result["digest"],
            after={"bindings": [[r[0], r[2]] for r in bindings]},
        )
    )
    return result


if __name__ == "__main__":
    from mu_contract_api.core.config import get_settings

    with sa.create_engine(get_settings().database_url).connect() as db:
        if db.dialect.name == "postgresql":
            db.execute(sa.text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        if db.scalar(sa.text("SELECT version_num FROM alembic_version")) != "20261215_0066":
            raise RuntimeError("expected schema 0066")
        print(json.dumps(plan(db), sort_keys=True))
