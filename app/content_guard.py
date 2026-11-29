import re
import time
from datetime import datetime, timedelta, timezone
from collections import defaultdict, deque

from aiogram import BaseMiddleware, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command
from aiogram.types import Message, ChatPermissions, ChatMemberUpdated

router = Router()

# Starter dictionary; admins can extend it per chat with /badword_add.
# Word-boundary matching helps avoid accidental matches.
BUILTIN_BAD_WORDS = {
    "блять", "блядь", "бля", "сука", "сучка", "хуй", "хуи", "хуев",
    "хер", "пизда", "пиздец", "ебать", "ебал", "еблан", "долбоеб",
    "мудак", "мудила", "гандон", "говно", "нахуй", "похуй", "fuck",
    "fucking", "shit", "bitch", "asshole", "motherfucker"
}

MEDIA_TYPES = {
    "photo": "photo", "video": "video", "gif": "animation",
    "sticker": "sticker", "voice": "voice", "videonote": "video_note",
    "document": "document", "audio": "audio", "contact": "contact",
    "location": "location", "venue": "venue", "poll": "poll",
    "dice": "dice", "game": "game",
}
DEFAULT_MEDIA = {key: False for key in MEDIA_TYPES}


def parse_duration(value: str) -> int | None:
    match = re.fullmatch(r"(\d+)(m|h|d)", value.lower())
    if not match:
        return None
    amount = int(match.group(1))
    seconds = amount * {"m": 60, "h": 3600, "d": 86400}[match.group(2)]
    return seconds if 60 <= seconds <= 30 * 86400 else None


def normalize(value: str) -> str:
    value = value.lower().replace("ё", "е")
    value = re.sub(r"[0о]", "о", value)
    value = re.sub(r"[3з]", "з", value)
    value = re.sub(r"[^a-zа-я0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


async def is_exempt(bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR)
    except Exception:
        return False


async def apply_violation(message: Message, db, settings: dict, reason: str):
    try:
        await message.delete()
    except (TelegramBadRequest, TelegramForbiddenError):
        return
    action = settings.get("action", "delete")
    duration = int(settings.get("mute_seconds", 600))
    if action == "mute":
        until = datetime.now(timezone.utc) + timedelta(seconds=duration)
        try:
            await message.chat.restrict(
                user_id=message.from_user.id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until,
            )
            async with db.pool.acquire() as conn:
                await conn.execute(
                    """INSERT INTO punishments(chat_id,user_id,kind,reason,moderator_id,expires_at)
                       VALUES($1,$2,'mute',$3,0,$4)""",
                    message.chat.id, message.from_user.id, reason, until,
                )
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
    elif action == "warn":
        async with db.pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO punishments(chat_id,user_id,kind,reason,moderator_id)
                   VALUES($1,$2,'warn',$3,0)""",
                message.chat.id, message.from_user.id, reason,
            )
    try:
        await message.answer(
            "🚫 Сообщение удалено: сработало правило чата."
            + (f" Пользователь ограничен на {duration // 60} мин." if action == "mute" else "")
        )
    except Exception:
        pass
    await db.log(0, "auto_" + action, message.chat.id, message.from_user.id, {"reason": reason})


class ContentGuard(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if not isinstance(event, Message) or not event.from_user or event.chat.type == "private":
            return await handler(event, data)
        if event.text and event.text.startswith("/"):
            return await handler(event, data)
        db, bot = data.get("db"), data.get("bot")
        if db is None or bot is None:
            return await handler(event, data)
        async with db.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT media_rules,badwords_enabled,badword_action,mute_seconds FROM content_guard_settings WHERE chat_id=$1",
                event.chat.id,
            )
            if row is None:
                return await handler(event, data)
            rules = dict(row["media_rules"] or {})
            if not row["badwords_enabled"] and not any(rules.values()):
                return await handler(event, data)
            words = await conn.fetch(
                "SELECT word FROM banned_words WHERE chat_id=$1 AND enabled=TRUE", event.chat.id
            )
        if await is_exempt(bot, event.chat.id, event.from_user.id):
            return await handler(event, data)
        if row:
            rules = dict(row["media_rules"] or {})
            for key, field in MEDIA_TYPES.items():
                if rules.get(key) and getattr(event, field, None):
                    await apply_violation(event, db, {"action": "delete"}, "media:" + key)
                    return None
            if row["badwords_enabled"]:
                text_value = event.text or event.caption or ""
                normalized = " " + normalize(text_value) + " "
                candidates = set(BUILTIN_BAD_WORDS)
                candidates.update(item["word"] for item in words)
                for candidate in candidates:
                    term = normalize(candidate)
                    if term and re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", normalized):
                        await apply_violation(
                            event, db,
                            {"action": row["badword_action"], "mute_seconds": row["mute_seconds"]},
                            "forbidden_word",
                        )
                        return None
        return await handler(event, data)


async def ensure_settings(db, chat_id: int):
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO content_guard_settings(chat_id) VALUES($1)
               ON CONFLICT(chat_id) DO NOTHING""", chat_id
        )


async def can_configure(message: Message, db) -> bool:
    return bool(message.chat.type != "private" and
                await db.has_permission(message.from_user.id, "settings.manage"))


@router.message(Command("media"))
async def media_command(message: Message, db):
    if not await can_configure(message, db):
        await message.answer("⛔ Нужны права настройки в группе.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or parts[1].lower() not in MEDIA_TYPES or parts[2].lower() not in ("on", "off"):
        await message.answer("Использование: /media photo|video|gif|sticker|voice|videonote|document|audio on|off")
        return
    key, enabled = parts[1].lower(), parts[2].lower() == "on"
    await ensure_settings(db, message.chat.id)
    async with db.pool.acquire() as conn:
        await conn.execute(
            """UPDATE content_guard_settings
               SET media_rules=jsonb_set(media_rules,$2::text[],to_jsonb($3::boolean),TRUE),updated_by=$4,updated_at=NOW()
               WHERE chat_id=$1""",
            message.chat.id, [key], enabled, message.from_user.id,
        )
    await db.log(message.from_user.id, "media_rule_changed", message.chat.id, None, {"type": key, "enabled": enabled})
    await message.answer(f"Ограничение {key}: " + ("включено." if enabled else "выключено."))


@router.message(Command("badwords"))
async def badwords_command(message: Message, db):
    if not await can_configure(message, db):
        await message.answer("⛔ Нужны права настройки в группе.")
        return
    parts = (message.text or "").split()
    if len(parts) == 2 and parts[1].lower() in ("on", "off"):
        await ensure_settings(db, message.chat.id)
        enabled = parts[1].lower() == "on"
        async with db.pool.acquire() as conn:
            await conn.execute(
                "UPDATE content_guard_settings SET badwords_enabled=$2,updated_by=$3,updated_at=NOW() WHERE chat_id=$1",
                message.chat.id, enabled, message.from_user.id,
            )
        await message.answer("Фильтр оскорблений " + ("включён." if enabled else "выключен."))
        return
    await message.answer(
        "Фильтр оскорблений: /badwords on|off\n"
        "Добавить слово: /badword_add слово\n"
        "Удалить слово: /badword_del слово\n"
        "Действие: /badword_action delete|warn|mute [10m|1h|1d]"
    )


@router.message(Command("badword_add"))
async def badword_add(message: Message, db):
    if not await can_configure(message, db):
        await message.answer("⛔ Недостаточно прав.")
        return
    word = (message.text or "").partition(" ")[2].strip().lower()
    if not 2 <= len(word) <= 64 or word.startswith("/"):
        await message.answer("Укажите одно слово или короткую фразу (2–64 символа).")
        return
    await ensure_settings(db, message.chat.id)
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO banned_words(chat_id,word,added_by) VALUES($1,$2,$3)
               ON CONFLICT(chat_id,word) DO UPDATE SET enabled=TRUE""",
            message.chat.id, word, message.from_user.id,
        )
    await message.answer("Добавлено в фильтр. Включите его командой /badwords on.")


@router.message(Command("badword_del"))
async def badword_del(message: Message, db):
    if not await can_configure(message, db):
        await message.answer("⛔ Недостаточно прав.")
        return
    word = (message.text or "").partition(" ")[2].strip().lower()
    if not word:
        await message.answer("Использование: /badword_del слово")
        return
    async with db.pool.acquire() as conn:
        result = await conn.execute("DELETE FROM banned_words WHERE chat_id=$1 AND word=$2", message.chat.id, word)
    await message.answer("Удалено из фильтра." if result.endswith("1") else "Такого слова в фильтре нет.")


@router.message(Command("badword_action"))
async def badword_action(message: Message, db):
    if not await can_configure(message, db):
        await message.answer("⛔ Недостаточно прав.")
        return
    parts = (message.text or "").split()
    if len(parts) not in (2, 3) or parts[1].lower() not in ("delete", "warn", "mute"):
        await message.answer("Использование: /badword_action delete|warn|mute [10m|1h|1d]")
        return
    action = parts[1].lower()
    seconds = parse_duration(parts[2]) if len(parts) == 3 else 600
    if action == "mute" and seconds is None:
        await message.answer("Допустимая длительность: 1m–30d.")
        return
    await ensure_settings(db, message.chat.id)
    async with db.pool.acquire() as conn:
        await conn.execute(
            """UPDATE content_guard_settings SET badword_action=$2,mute_seconds=$3,
               updated_by=$4,updated_at=NOW() WHERE chat_id=$1""",
            message.chat.id, action, seconds or 600, message.from_user.id,
        )
    await message.answer(f"Действие фильтра: {action}" + (f", мут {seconds // 60} мин." if action == "mute" else "") + ".")


class AntiRaid:
    def __init__(self):
        self.joins = defaultdict(deque)

    async def on_member_update(self, update: ChatMemberUpdated, db, bot):
        old = update.old_chat_member.status
        new = update.new_chat_member.status
        if new not in (ChatMemberStatus.MEMBER, ChatMemberStatus.RESTRICTED) or old in (
            ChatMemberStatus.MEMBER, ChatMemberStatus.RESTRICTED, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR
        ):
            return
        chat_id = update.chat.id
        async with db.pool.acquire() as conn:
            cfg = await conn.fetchrow("SELECT * FROM raid_settings WHERE chat_id=$1", chat_id)
        if not cfg or not cfg["enabled"]:
            return
        now = time.monotonic()
        q = self.joins[chat_id]
        q.append(now)
        while q and now - q[0] > cfg["interval_seconds"]:
            q.popleft()
        if len(q) >= cfg["join_threshold"]:
            until = datetime.now(timezone.utc) + timedelta(seconds=cfg["quarantine_seconds"])
            try:
                await bot.restrict_chat_member(
                    chat_id, update.new_chat_member.user.id,
                    permissions=ChatPermissions(can_send_messages=False),
                    until_date=until,
                )
                await bot.send_message(
                    chat_id,
                    f"🚨 Обнаружен возможный рейд: за короткое время вступило {len(q)} участников. "
                    f"Новый участник временно помещён в карантин на {cfg['quarantine_seconds'] // 60} мин."
                )
                await db.log(0, "anti_raid_triggered", chat_id, update.new_chat_member.user.id, {"joins": len(q)})
            except (TelegramBadRequest, TelegramForbiddenError):
                pass


@router.message(Command("antiraid"))
async def antiraid_command(message: Message, db):
    if not await can_configure(message, db):
        await message.answer("⛔ Нужны права настройки в группе.")
        return
    parts = (message.text or "").split()
    if len(parts) not in (2, 4) or parts[1].lower() not in ("on", "off"):
        await message.answer("Использование: /antiraid on|off или /antiraid on 8 20 (вступлений за секунды)")
        return
    enabled = parts[1].lower() == "on"
    threshold, interval = 8, 20
    if len(parts) == 4:
        if not parts[2].isdigit() or not parts[3].isdigit():
            await message.answer("Порог и интервал должны быть числами.")
            return
        threshold, interval = int(parts[2]), int(parts[3])
    if not 3 <= threshold <= 50 or not 5 <= interval <= 120:
        await message.answer("Допустимо: 3–50 вступлений за 5–120 секунд.")
        return
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO raid_settings(chat_id,enabled,join_threshold,interval_seconds)
               VALUES($1,$2,$3,$4) ON CONFLICT(chat_id) DO UPDATE SET
               enabled=$2,join_threshold=$3,interval_seconds=$4,updated_by=$5,updated_at=NOW()""",
            message.chat.id, enabled, threshold, interval, message.from_user.id,
        )
    await db.log(message.from_user.id, "antiraid_changed", message.chat.id, None,
                 {"enabled": enabled, "threshold": threshold, "interval": interval})
    await message.answer(
        "Антирейд " + ("включён" if enabled else "выключен") +
        (f": порог {threshold} вступлений за {interval} сек. Новички при срабатывании получают карантин." if enabled else ".")
    )


@router.chat_member()
async def member_update(update: ChatMemberUpdated, db, bot, anti_raid):
    await anti_raid.on_member_update(update, db, bot)
