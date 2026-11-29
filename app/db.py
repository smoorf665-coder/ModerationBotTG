import asyncpg

SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_owner (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    telegram_id BIGINT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS roles (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    permissions JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_system BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE IF NOT EXISTS user_roles (
    telegram_id BIGINT PRIMARY KEY,
    role_id BIGINT NOT NULL REFERENCES roles(id) ON DELETE RESTRICT,
    assigned_by BIGINT,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS punishments (
    id BIGSERIAL PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('warn','mute','ban','kick')),
    reason TEXT NOT NULL,
    moderator_id BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ,
    active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS moderation_log (
    id BIGSERIAL PRIMARY KEY,
    chat_id BIGINT,
    actor_id BIGINT NOT NULL,
    target_id BIGINT,
    action TEXT NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS owner_transfer (
    id BIGSERIAL PRIMARY KEY,
    from_user BIGINT NOT NULL,
    to_user BIGINT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','accepted','cancelled','expired')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL
);
INSERT INTO roles(name, permissions, is_system) VALUES
('owner', '{"*": true}', TRUE),
('deputy', '{"roles.manage": true, "moderation.manage": true, "settings.manage": true, "warn": true, "mute": true, "ban": true, "unban": true, "kick": true}', TRUE),
('moderator', '{"warn": true, "mute": true, "ban": true, "unban": true, "kick": true}', TRUE),
('helper', '{"warn": true}', TRUE)
ON CONFLICT (name) DO NOTHING;
"""

class Database:
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.pool: asyncpg.Pool | None = None

    async def connect(self):
        self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=5, command_timeout=30)

    async def initialize(self, initial_owner_id: int | None):
        async with self.pool.acquire() as conn:
            await conn.execute(SCHEMA)
            owner_exists = await conn.fetchval("SELECT EXISTS(SELECT 1 FROM bot_owner WHERE id=1)")
            if not owner_exists:
                if initial_owner_id is None:
                    raise RuntimeError("Set INITIAL_OWNER_ID to your Telegram numeric user ID for first startup")
                async with conn.transaction():
                    await conn.execute("INSERT INTO bot_owner(id, telegram_id) VALUES(1, $1)", initial_owner_id)
                    owner_role = await conn.fetchval("SELECT id FROM roles WHERE name='owner'")
                    await conn.execute(
                        """INSERT INTO user_roles(telegram_id, role_id)
                           VALUES($1, $2) ON CONFLICT (telegram_id) DO UPDATE SET role_id=EXCLUDED.role_id""",
                        initial_owner_id, owner_role
                    )
            # Ensure current owner has the owner role; remove stale owner wildcard from former owners.
            current_owner = await conn.fetchval("SELECT telegram_id FROM bot_owner WHERE id=1")
            owner_role = await conn.fetchval("SELECT id FROM roles WHERE name='owner'")
            await conn.execute(
                """INSERT INTO user_roles(telegram_id,role_id) VALUES($1,$2)
                   ON CONFLICT(telegram_id) DO UPDATE SET role_id=EXCLUDED.role_id""",
                current_owner, owner_role
            )
            await conn.execute(
                """UPDATE user_roles SET role_id=(SELECT id FROM roles WHERE name='deputy')
                   WHERE role_id=$1 AND telegram_id<>$2""", owner_role, current_owner
            )

    async def is_owner(self, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM bot_owner WHERE id=1 AND telegram_id=$1)", user_id
            )

    async def get_owner(self) -> int | None:
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT telegram_id FROM bot_owner WHERE id=1")

    async def log(self, actor_id: int, action: str, chat_id=None, target_id=None, details=None):
        import json
        async with self.pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO moderation_log(chat_id, actor_id, target_id, action, details)
                   VALUES($1,$2,$3,$4,$5::jsonb)""",
                chat_id, actor_id, target_id, action, json.dumps(details or {})
            )

    async def close(self):
        if self.pool:
            await self.pool.close()
