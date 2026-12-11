from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ...core.db import utcnow
from .models import AuditLog

GENESIS = "0" * 64


def _canonical(row: dict[str, Any]) -> str:
    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _row_material(org_id: uuid.UUID | None, actor: str, actor_email: str | None, action: str, entity: str | None,
                  entity_id: str | None, data: dict[str, Any], ip: str | None, ts: datetime) -> dict[str, Any]:
    return {
        "org_id": str(org_id) if org_id else None,
        "actor": actor,
        "actor_email": actor_email,
        "action": action,
        "entity": entity,
        "entity_id": entity_id,
        "data": data,
        "ip": ip,
        "ts": ts.isoformat(),
    }


def compute_hash(prev_hash: str, material: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + _canonical(material)).encode()).hexdigest()


def append(
    db: Session,
    action: str,
    *,
    actor: str,
    org_id: uuid.UUID | None = None,
    actor_email: str | None = None,
    entity: str | None = None,
    entity_id: Any = None,
    data: dict[str, Any] | None = None,
    ip: str | None = None,
) -> AuditLog:
    """Append to the chain inside the caller's transaction (commit is the caller's job)."""
    if db.get_bind().dialect.name == "postgresql":
        # serialise chain appends across concurrent transactions
        db.execute(text("SELECT pg_advisory_xact_lock(7231001)"))
    prev = db.execute(select(AuditLog.row_hash).order_by(AuditLog.seq.desc()).limit(1)).scalar_one_or_none() or GENESIS
    ts = utcnow()
    payload = json.loads(_canonical(data or {}))  # normalise to what the DB will return
    eid = str(entity_id) if entity_id is not None else None
    material = _row_material(org_id, actor, actor_email, action, entity, eid, payload, ip, ts)
    row = AuditLog(
        org_id=org_id, actor=actor, actor_email=actor_email, action=action, entity=entity, entity_id=eid,
        data=payload, ip=ip, ts=ts, prev_hash=prev, row_hash=compute_hash(prev, material),
    )
    db.add(row)
    db.flush()
    return row


def verify_chain(db: Session) -> dict[str, Any]:
    prev = GENESIS
    n = 0
    for row in db.execute(select(AuditLog).order_by(AuditLog.seq).execution_options(yield_per=1000)).scalars():
        material = _row_material(row.org_id, row.actor, row.actor_email, row.action, row.entity, row.entity_id,
                                 row.data, row.ip, row.ts)
        if row.prev_hash != prev or compute_hash(prev, material) != row.row_hash:
            return {"ok": False, "length": n, "broken_at": row.seq}
        prev = row.row_hash
        n += 1
    return {"ok": True, "length": n, "head": prev if n else None}


def to_public(row: AuditLog) -> dict[str, Any]:
    return {
        "id": row.seq,
        "seq": row.seq,
        "ts": row.ts.isoformat(),
        "org_id": str(row.org_id) if row.org_id else None,
        "actor": row.actor_email or row.actor,
        "actor_id": row.actor,
        "action": row.action,
        "target": f"{row.entity}:{row.entity_id}" if row.entity else None,
        "entity": row.entity,
        "entity_id": row.entity_id,
        "data": row.data,
        "ip": row.ip,
        "hash": row.row_hash,
        "prev_hash": row.prev_hash,
    }
