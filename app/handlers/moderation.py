from datetime import datetime, timedelta, timezone
from aiogram import Router, Bot, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, ChatPermissions
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

router = Router()
PERMISSIONS = {
    "warn": "warn", "mute": "mute", "unmute": "mute",
    "ban": "ban", "unban": "unban", "kick": "kick",
    "warnings": "warn", "unwarn": "warn",
}

async def can_moderate(message: Message, db, permission: str) -> bool:
    if await db.is_owner(message.from_user.id):
        return True
    async with db.pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT r.permissions FROM user_roles ur JOIN roles r ON r.id=ur.role_id
               WHERE ur.telegram_id=$1""", message.from_user.id
        )
    permissions = row["permissions"] if row else {}
    return bool(permissions.get("*") or permissions.get(permission))

async def _allowed(message: Message, db, permission: str) -> bool:
    if message.chat.type == "private":
        await message.answer("Эту команду нужно использовать в группе.")
        return False
    if not await can_moderate(message, db, permission):
        await message.answer("⛔ Недостаточно прав.")
        return False
    return True

async def _target(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer("Ответьте на сообщение участника этой командой.")
        return None
    target = message.reply_to_message.from_user
    if target.is_bot or target.id == message.from_user.id:
        await message.answer("Нельзя применить это действие к боту или самому себе.")
        return None
    return target

async def _protect_admins(bot: Bot, chat_id: int, target_id: int) -> bool:
    member = await bot.get_chat_member(chat_id, target_id)
    return member.status in (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR)

def _args(message: Message):
    parts = (message.text or "").split(maxsplit=1)
    return parts[1] if len(parts) > 1 else ""

def _duration_and_reason(raw: str, default_reason="Причина не указана"):
    parts = raw.split(maxsplit=1)
    if not parts:
        return None, default_reason
    token = parts[0].lower()
    units = {"m": 60, "min": 60, "h": 3600, "d": 86400, "w": 604800}
    if len(token) > 1 and token[-1] in units and token[:-1].isdigit():
        seconds = int(token[:-1]) * units[token[-1]]
        if seconds < 60 or seconds > 366 * 86400:
            raise ValueError("Срок должен быть от 1 минуты до 366 дней.")
        return seconds, parts[1] if len(parts) > 1 else default_reason
    return None, raw or default_reason

async def _record(db, message, target_id, kind, reason, expires_at=None):
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO punishments(chat_id,user_id,kind,reason,moderator_id,expires_at)
               VALUES($1,$2,$3,$4,$5,$6)""",
            message.chat.id, target_id, kind, reason, message.from_user.id, expires_at
        )
    await db.log(message.from_user.id, kind, message.chat.id, target_id,
                 {"reason": reason, "expires_at": expires_at.isoformat() if expires_at else None})

async def _deactivate(db, chat_id, user_id, kind):
    async with db.pool.acquire() as conn:
        await conn.execute(
            """UPDATE punishments SET active=FALSE
               WHERE chat_id=$1 AND user_id=$2 AND kind=$3 AND active=TRUE""",
            chat_id, user_id, kind
        )

@router.message(Command("warn"))
async def warn(message: Message, db):
    if not await _allowed(message, db, "warn"): return
    target = await _target(message)
    if not target: return
    reason = _args(message) or "Причина не указана"
    await _record(db, message, target.id, "warn", reason)
    async with db.pool.acquire() as conn:
        count = await conn.fetchval(
            """SELECT COUNT(*) FROM punishments WHERE chat_id=$1 AND user_id=$2
               AND kind='warn' AND active=TRUE""", message.chat.id, target.id
        )
    await message.answer(f"⚠️ Предупреждение выдано пользователю <a href=\"tg://user?id={target.id}\">{target.full_name}</a>. Активных предупреждений: <b>{count}</b>.\nПричина: {reason}")

@router.message(Command("warnings"))
async def warnings(message: Message, db):
    if not await _allowed(message, db, "warn"): return
    target = await _target(message)
    if not target: return
    async with db.pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT id,reason,created_at FROM punishments WHERE chat_id=$1 AND user_id=$2
               AND kind='warn' AND active=TRUE ORDER BY id DESC LIMIT 20""",
            message.chat.id, target.id
        )
    if not rows:
        await message.answer("У пользователя нет активных предупреждений.")
        return
    lines = [f"#{r['id']} — {r['reason']} ({r['created_at']:%d.%m.%Y %H:%M})" for r in rows]
    await message.answer("⚠️ <b>Предупреждения:</b>\n" + "\n".join(lines))

@router.message(Command("unwarn"))
async def unwarn(message: Message, db):
    if not await _allowed(message, db, "warn"): return
    target = await _target(message)
    if not target: return
    raw = _args(message)
    if not raw.isdigit():
        await message.answer("Использование: ответьте на сообщение и укажите /unwarn ID_предупреждения")
        return
    async with db.pool.acquire() as conn:
        result = await conn.execute(
            """UPDATE punishments SET active=FALSE WHERE id=$1 AND chat_id=$2 AND user_id=$3
               AND kind='warn' AND active=TRUE""", int(raw), message.chat.id, target.id
        )
    if result.endswith(" 0"):
        await message.answer("Активное предупреждение с таким ID не найдено.")
    else:
        await db.log(message.from_user.id, "unwarn", message.chat.id, target.id, {"warning_id": int(raw)})
        await message.answer("Предупреждение снято.")

@router.message(Command("mute"))
async def mute(message: Message, db, bot: Bot):
    if not await _allowed(message, db, "mute"): return
    target = await _target(message)
    if not target: return
    try:
        seconds, reason = _duration_and_reason(_args(message))
        until = datetime.now(timezone.utc) + timedelta(seconds=seconds) if seconds else None
        if await _protect_admins(bot, message.chat.id, target.id):
            await message.answer("Нельзя ограничить администратора или создателя группы.")
            return
        await bot.restrict_chat_member(message.chat.id, target.id,
            ChatPermissions(can_send_messages=False, can_send_audios=False, can_send_documents=False,
                can_send_photos=False, can_send_videos=False, can_send_video_notes=False,
                can_send_voice_notes=False, can_send_polls=False, can_send_other_messages=False,
                can_add_web_page_previews=False), until_date=until)
        await _record(db, message, target.id, "mute", reason, until)
        await message.answer(f"🔇 Пользователь ограничен. Срок: {seconds // 60} мин." if seconds else "🔇 Пользователь ограничен бессрочно.")
    except ValueError as e: await message.answer(str(e))
    except (TelegramBadRequest, TelegramForbiddenError) as e: await message.answer(f"Telegram не выполнил мут: {e}")

@router.message(Command("unmute"))
async def unmute(message: Message, db, bot: Bot):
    if not await _allowed(message, db, "mute"): return
    target = await _target(message)
    if not target: return
    try:
        chat = await bot.get_chat(message.chat.id)
        permissions = chat.permissions or ChatPermissions(can_send_messages=True, can_send_audios=True,
            can_send_documents=True, can_send_photos=True, can_send_videos=True,
            can_send_video_notes=True, can_send_voice_notes=True, can_send_polls=True,
            can_send_other_messages=True, can_add_web_page_previews=True)
        await bot.restrict_chat_member(message.chat.id, target.id, permissions)
        await _deactivate(db, message.chat.id, target.id, "mute")
        await db.log(message.from_user.id, "unmute", message.chat.id, target.id)
        await message.answer("🔊 Ограничения сняты.")
    except (TelegramBadRequest, TelegramForbiddenError) as e: await message.answer(f"Не удалось снять мут: {e}")

@router.message(Command("ban"))
async def ban(message: Message, db, bot: Bot):
    if not await _allowed(message, db, "ban"): return
    target = await _target(message)
    if not target: return
    try:
        seconds, reason = _duration_and_reason(_args(message))
        if await _protect_admins(bot, message.chat.id, target.id):
            await message.answer("Нельзя заблокировать администратора или создателя группы.")
            return
        until = datetime.now(timezone.utc) + timedelta(seconds=seconds) if seconds else None
        await bot.ban_chat_member(message.chat.id, target.id, until_date=until)
        await _record(db, message, target.id, "ban", reason, until)
        await message.answer(f"⛔ Пользователь заблокирован. Причина: {reason}")
    except ValueError as e: await message.answer(str(e))
    except (TelegramBadRequest, TelegramForbiddenError) as e: await message.answer(f"Telegram не выполнил бан: {e}")

@router.message(Command("unban"))
async def unban(message: Message, db, bot: Bot):
    if not await _allowed(message, db, "unban"): return
    target = await _target(message)
    if not target: return
    try:
        await bot.unban_chat_member(message.chat.id, target.id, only_if_banned=True)
        await _deactivate(db, message.chat.id, target.id, "ban")
        await db.log(message.from_user.id, "unban", message.chat.id, target.id)
        await message.answer("✅ Блокировка снята.")
    except (TelegramBadRequest, TelegramForbiddenError) as e: await message.answer(f"Не удалось снять бан: {e}")

@router.message(Command("kick"))
async def kick(message: Message, db, bot: Bot):
    if not await _allowed(message, db, "kick"): return
    target = await _target(message)
    if not target: return
    try:
        if await _protect_admins(bot, message.chat.id, target.id):
            await message.answer("Нельзя исключить администратора или создателя группы.")
            return
        await bot.ban_chat_member(message.chat.id, target.id)
        await bot.unban_chat_member(message.chat.id, target.id, only_if_banned=True)
        await _record(db, message, target.id, "kick", _args(message) or "Причина не указана")
        await message.answer("👢 Пользователь исключён из группы.")
    except (TelegramBadRequest, TelegramForbiddenError) as e: await message.answer(f"Не удалось исключить: {e}")

@router.message(Command("modlog"))
async def modlog(message: Message, db):
    if not await _allowed(message, db, "moderation.manage"): return
    async with db.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT actor_id,target_id,action,created_at FROM moderation_log WHERE chat_id=$1 ORDER BY id DESC LIMIT 15",
            message.chat.id)
    if not rows:
        await message.answer("Журнал пока пуст.")
        return
    lines = [f"{r['created_at']:%d.%m %H:%M} — {r['action']} — {r['actor_id']} → {r['target_id'] or '—'}" for r in rows]
    await message.answer("<b>Журнал модерации</b>\n" + "\n".join(lines))
