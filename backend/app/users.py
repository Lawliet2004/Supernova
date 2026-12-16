"""Signed-in accounts: a local mirror of the Firebase profile, refreshed as users show up."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from app.auth import Principal
from app.db import Database, User

TOUCH_EVERY_S = 300  # at most one profile write per user per 5 minutes


class UserStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._touched: dict[str, float] = {}

    async def touch(self, p: Principal) -> None:
        """Create the user row on first sight; refresh profile and last-seen periodically."""
        if p.is_local:
            return
        now = time.monotonic()
        if now - self._touched.get(p.uid, -TOUCH_EVERY_S) < TOUCH_EVERY_S:
            return
        self._touched[p.uid] = now
        if len(self._touched) > 50_000:
            self._touched.clear()
        async with self.db.sessionmaker() as s:
            u = await s.get(User, p.uid)
            if u is None:
                u = User(id=p.uid)
                s.add(u)
            u.email = p.email
            u.email_verified = p.email_verified
            u.display_name = p.name
            u.photo_url = p.picture
            u.sign_in_provider = p.provider[:32]
            u.last_seen_at = datetime.now(UTC)
            await s.commit()

    async def get(self, uid: str) -> dict[str, Any] | None:
        async with self.db.sessionmaker() as s:
            u = await s.get(User, uid)
        if u is None:
            return None
        return {"uid": u.id, "created_at": u.created_at.isoformat(),
                "last_seen_at": u.last_seen_at.isoformat()}

    def forget(self, uid: str) -> None:
        self._touched.pop(uid, None)
