from __future__ import annotations

import secrets
from typing import Dict, List, Optional
import aiosqlite


class Database:
    def __init__(self, db_path: str):
        self.db_path = db_path

    async def init_db(self):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS verified_users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    email TEXT,
                    access_token TEXT NOT NULL,
                    refresh_token TEXT,
                    verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS recovery_keys (
                    key_code TEXT PRIMARY KEY,
                    member_count INTEGER NOT NULL,
                    is_used INTEGER NOT NULL DEFAULT 0,
                    used_by TEXT,
                    target_guild_id TEXT,
                    used_at TIMESTAMP
                )
                """
            )
            await db.commit()

    async def upsert_user(
        self,
        user_id: str,
        username: str,
        email: Optional[str],
        access_token: str,
        refresh_token: Optional[str],
    ):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO verified_users (user_id, username, email, access_token, refresh_token)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    email = excluded.email,
                    access_token = excluded.access_token,
                    refresh_token = excluded.refresh_token,
                    verified_at = CURRENT_TIMESTAMP
                """,
                (str(user_id), username, email, access_token, refresh_token),
            )
            await db.commit()

    async def get_verified_user_count(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM verified_users")
            row = await cursor.fetchone()
            return int(row[0]) if row else 0

    async def get_users_for_recovery(self, limit: int) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT user_id, username, email, access_token
                FROM verified_users
                ORDER BY verified_at ASC
                LIMIT ?
                """,
                (limit,),
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def create_recovery_key(self, member_count: int) -> str:
        key_code = f"REC-{secrets.token_hex(4).upper()}-{secrets.token_hex(2).upper()}"
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO recovery_keys (key_code, member_count, is_used)
                VALUES (?, ?, 0)
                """,
                (key_code, member_count),
            )
            await db.commit()
        return key_code

    async def claim_recovery_key(
        self, key_code: str, used_by: str, target_guild_id: str
    ) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT key_code, member_count, is_used
                FROM recovery_keys
                WHERE key_code = ?
                """,
                (key_code.strip(),),
            )
            row = await cursor.fetchone()
            if not row or row["is_used"] == 1:
                return None

            await db.execute(
                """
                UPDATE recovery_keys
                SET is_used = 1, used_by = ?, target_guild_id = ?, used_at = CURRENT_TIMESTAMP
                WHERE key_code = ? AND is_used = 0
                """,
                (str(used_by), str(target_guild_id), key_code.strip()),
            )
            await db.commit()
            return {"key_code": row["key_code"], "member_count": row["member_count"]}

    async def refund_recovery_key(self, key_code: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                UPDATE recovery_keys
                SET is_used = 0, used_by = NULL, target_guild_id = NULL, used_at = NULL
                WHERE key_code = ?
                """,
                (key_code.strip(),),
            )
            await db.commit()