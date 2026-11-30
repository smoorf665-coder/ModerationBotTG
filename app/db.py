import json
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
    telegram_id BIGINT NOT NULL,
    role_id BIGINT NOT NULL REFERENCES roles(id) ON DELETE RESTRICT,
    assigned_by BIGINT,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (telegram_id, role_id)
);
CREATE TABLE IF NOT EXISTS pending_mutes (
    chat_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    reason TEXT NOT NULL DEFAULT 'Причина не указана',
    moderator_id BIGINT NOT NULL,
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY(chat_id,user_id)
);
CREATE INDEX IF NOT EXISTS idx_pending_mutes_expiry ON pending_mutes(expires_at);
CREATE TABLE IF NOT EXISTS chat_users (
    chat_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    full_name TEXT NOT NULL,
    username TEXT,
    last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY(chat_id,user_id)
);
CREATE INDEX IF NOT EXISTS idx_chat_users_username ON chat_users(chat_id,lower(username));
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
ALTER TABLE owner_transfer ADD COLUMN IF NOT EXISTS token TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_owner_transfer_token ON owner_transfer(token) WHERE token IS NOT NULL;
CREATE TABLE IF NOT EXISTS chat_settings (
    chat_id BIGINT PRIMARY KEY,
    antiflood_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    max_messages INTEGER NOT NULL DEFAULT 6,
    interval_seconds INTEGER NOT NULL DEFAULT 8,
    delete_flood BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by BIGINT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS content_guard_settings (
    chat_id BIGINT PRIMARY KEY,
    media_rules JSONB NOT NULL DEFAULT '{"photo":false,"video":false,"gif":false,"sticker":false,"voice":false,"videonote":false,"document":false,"audio":false,"contact":false,"location":false,"venue":false,"poll":false,"dice":false,"game":false}'::jsonb,
    badwords_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    badword_action TEXT NOT NULL DEFAULT 'delete' CHECK (badword_action IN ('delete','warn','mute')),
    mute_seconds INTEGER NOT NULL DEFAULT 600,
    updated_by BIGINT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS banned_words (
    id BIGSERIAL PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    word TEXT NOT NULL,
    added_by BIGINT,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(chat_id,word)
);
CREATE TABLE IF NOT EXISTS raid_settings (
    chat_id BIGINT PRIMARY KEY,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    join_threshold INTEGER NOT NULL DEFAULT 8,
    interval_seconds INTEGER NOT NULL DEFAULT 20,
    quarantine_seconds INTEGER NOT NULL DEFAULT 600,
    updated_by BIGINT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_banned_words_chat_enabled ON banned_words(chat_id) WHERE enabled=TRUE;
CREATE INDEX IF NOT EXISTS idx_punishments_chat_user_active ON punishments(chat_id,user_id,kind) WHERE active=TRUE;
CREATE INDEX IF NOT EXISTS idx_modlog_chat_created ON moderation_log(chat_id,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_owner_transfer_pending ON owner_transfer(status,expires_at);
INSERT INTO roles(name, permissions, is_system) VALUES
('owner', '{"*": true}', TRUE),
('deputy', '{"roles.manage": true, "moderation.manage": true, "settings.manage": true, "warn": true, "mute": true, "ban": true, "unban": true, "kick": true}', TRUE),
('moderator', '{"warn": true, "mute": true, "moderation.manage": true}', TRUE),
('helper', '{"warn": true}', TRUE)
ON CONFLICT (name) DO NOTHING;
"""

class Database:
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.pool: asyncpg.Pool | None = None

    async def connect(self):
        self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=10, command_timeout=30)

    async def initialize(self, initial_owner_id: int | None):
        async with self.pool.acquire() as conn:
            await conn.execute(SCHEMA)
            async with conn.transaction():
                # Preserve existing assignments while migrating to many roles per user.
                await conn.execute("ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS user_roles_pkey")
                await conn.execute("ALTER TABLE user_roles ADD CONSTRAINT user_roles_pkey PRIMARY KEY (telegram_id, role_id)")
                current_owner = await conn.fetchval("SELECT telegram_id FROM bot_owner WHERE id=1 FOR UPDATE")
                if current_owner is None:
                    if initial_owner_id is None:
                        raise RuntimeError("Set INITIAL_OWNER_ID for the first database startup")
                    await conn.execute("INSERT INTO bot_owner(id,telegram_id) VALUES(1,$1)", initial_owner_id)
                    current_owner = initial_owner_id
                # Migrate only the untouched legacy moderator defaults. Any customized
                # permission set is preserved across restarts.
                await conn.execute(
                    """UPDATE roles SET permissions='{"warn":true,"mute":true,"moderation.manage":true}'::jsonb
                       WHERE name='moderator' AND is_system=TRUE
                         AND permissions='{"warn":true,"mute":true,"ban":true,"unban":true,"kick":true,"moderation.manage":true}'::jsonb"""
                )
                owner_role = await conn.fetchval("SELECT id FROM roles WHERE name='owner'")
                deputy_role = await conn.fetchval("SELECT id FROM roles WHERE name='deputy'")
                await conn.execute(
                    """INSERT INTO user_roles(telegram_id,role_id) VALUES($1,$2)
                       ON CONFLICT(telegram_id,role_id) DO NOTHING""",
                    current_owner, owner_role
                )
                # Remove stale wildcard owner roles left by earlier ownership transfers.
                await conn.execute(
                    """UPDATE user_roles SET role_id=$1
                       WHERE role_id=$2 AND telegram_id<>$3""",
                    deputy_role, owner_role, current_owner
                )

    async def is_owner(self, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            return bool(await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM bot_owner WHERE id=1 AND telegram_id=$1)", user_id
            ))

    async def get_owner(self) -> int | None:
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT telegram_id FROM bot_owner WHERE id=1")

    async def permissions(self, user_id: int) -> dict:
        if await self.is_owner(user_id):
            return {"*": True}
        async with self.pool.acquire() as conn:
            value = await conn.fetchval(
                """SELECT COALESCE(jsonb_object_agg(permission_key, permission_value), '{}'::jsonb)
                   FROM (
                       SELECT item.key AS permission_key, to_jsonb(bool_or(item.value::boolean)) AS permission_value
                       FROM user_roles ur
                       JOIN roles r ON r.id=ur.role_id
                       CROSS JOIN LATERAL jsonb_each_text(r.permissions) AS item(key,value)
                       WHERE ur.telegram_id=$1
                       GROUP BY item.key
                   ) merged""", user_id
            )
        return dict(value or {})

    async def has_permission(self, user_id: int, permission: str) -> bool:
        p = await self.permissions(user_id)
        return bool(p.get("*") or p.get(permission))

    async def log(self, actor_id: int, action: str, chat_id=None, target_id=None, details=None):
        async with self.pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO moderation_log(chat_id,actor_id,target_id,action,details)
                   VALUES($1,$2,$3,$4,$5::jsonb)""",
                chat_id, actor_id, target_id, action, json.dumps(details or {}, ensure_ascii=False)
            )

    async def close(self):
        if self.pool:
            await self.pool.close()
