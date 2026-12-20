"""Turn an existing session into a non-authenticating, expiring logout job."""

import asyncio
import logging
from time import time

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError

from mu_contract_api.core.dependencies import _cached_session_factory

from .models import StaffSession
from .staff import staff_call

log = logging.getLogger(__name__)


def revoke(db, digest):
    db.execute(
        update(StaffSession)
        .where(StaffSession.digest == digest, StaffSession.purpose == "session")
        .values(purpose="r:0000000000")
    )


def drain_one(settings):
    factory = _cached_session_factory(settings.database_url, False)
    now = int(time())
    with factory.begin() as db:
        row = db.scalar(
            select(StaffSession)
            .where(StaffSession.purpose.between("r:0000000000", f"r:{now:010d}:99"))
            .order_by(StaffSession.purpose, StaffSession.expires_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return False
        if row.expires_at <= now:
            db.delete(row)
            return True
        digest, handle = row.digest, row.secret
        # Lease before network I/O, including across process restarts.
        attempt = int(row.purpose[13:] or 0)
        next_try = now + min(3600, 30 * 2**attempt)
        row.purpose = lease = f"r:{next_try:010d}:{min(7, attempt + 1):02d}"
    try:
        result = staff_call(settings, "logout", {}, handle)
    except HTTPException:
        return False
    if result.get("revoked") is not True:
        log.warning("staff logout unconfirmed")
        return False
    with factory.begin() as db:
        db.execute(
            delete(StaffSession).where(StaffSession.digest == digest, StaffSession.purpose == lease)
        )
    return True


async def compensate(settings, stop):
    while not stop.is_set():
        try:
            busy = await asyncio.to_thread(drain_one, settings)
        except SQLAlchemyError as exc:
            log.warning("staff compensation db=%s", type(exc).__name__)
            busy = False
        try:
            await asyncio.wait_for(stop.wait(), timeout=0.25 if busy else 5)
        except TimeoutError:
            pass
