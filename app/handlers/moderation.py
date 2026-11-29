import html
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from aiogram import Router, Bot
from aiogram.filters import Command
from aiogram.types import Message, ChatPermissions, ChatMemberUpdated
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

router = Router()
USERNAME_RE = re.compile(r"^@([A-Za-z0-9_]{5,32})$")
ID_RE = re.compile(r"^-?\d{5,20}$")

@dataclass
class Target:
    id: int
    full_name: str
    username: str | None = None

    @property
    def mention(self) -> str:
        name = html.escape(self.full_name or str(self.id))
        label = f"{name} (@{html.escape(self.username)})" if self.username else name
        return f'<a href="tg://user?id={self.id}">{label}</a>'

PERMISSION = {"warn":"warn","warnings":"warn","unwarn":"warn","mute":"mute","unmute":"mute",
              "ban":"ban","unban":"unban","kick":"kick","modlog":"moderation.manage","userinfo":"moderation.manage"}

async def allowed(message: Message, db, permission: str) -> bool:
    if message.chat.type == "private":
        await message.answer("Эту команду нужно использовать в группе.")
        return False
    if not await db.has_permission(message.from_user.id, permission):
        await message.answer("⛔ Недостаточно прав.")
        return False
    return True

def split_args(message: Message) -> list[str]:
    return (message.text or "").split()[1:]

async def resolve_target(message: Message, db, tokens: list[str], *, required: bool = True):
    """Reply, numeric Telegram ID, or previously seen @username in this chat."""
    replied = message.reply_to_message.from_user if message.reply_to_message else None
    token = tokens[0] if tokens else None
    explicit = bool(token and (USERNAME_RE.fullmatch(token) or ID_RE.fullmatch(token)))
    if replied and not explicit:
        user = replied
        remaining = tokens
        target = Target(user.id, user.full_name, user.username)
    elif explicit:
        remaining = tokens[1:]
        if ID_RE.fullmatch(token):
            user_id = int(token)
            async with db.pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT user_id, full_name, username FROM chat_users WHERE chat_id=$1 AND user_id=$2",
                    message.chat.id, user_id)
        else:
            username = token[1:].lower()
            async with db.pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT user_id, full_name, username FROM chat_users WHERE chat_id=$1 AND lower(username)=$2",
                    message.chat.id, username)
            if not row:
                await message.answer("Не нашёл этого @username среди участников, которых бот уже видел. Попросите пользователя написать любое сообщение в группе или используйте ответ на его сообщение / Telegram ID.")
                return None, []
        if ID_RE.fullmatch(token) and not row:
            target = Target(user_id, str(user_id), None)
        else:
            if not row:
                await message.answer("Не нашёл этот @username среди пользователей, которых бот уже видел. Попросите пользователя написать в группе или используйте его Telegram ID.")
                return None, []
            target = Target(row["user_id"], row["full_name"] or str(row["user_id"]), row["username"])
    else:
        if required:
            await message.answer("Укажите @username или Telegram ID либо ответьте на сообщение пользователя.")
        return None, tokens
    if target.id == message.from_user.id:
        await message.answer("Нельзя применить это действие к самому себе.")
        return None, []
    return target, remaining

def parse_duration(raw: str):
    p=raw.split(maxsplit=1)
    if not p: return None, "Причина не указана"
    token=p[0].lower()
    units={"m":60,"min":60,"h":3600,"d":86400,"w":604800}
    if len(token)>1 and token[-1] in units and token[:-1].isdigit():
        seconds=int(token[:-1])*units[token[-1]]
        if seconds<60 or seconds>366*86400:
            raise ValueError("Срок должен быть от 1 минуты до 366 дней.")
        return seconds, p[1] if len(p)>1 else "Причина не указана"
    return None, raw or "Причина не указана"

async def protected_target(bot: Bot, chat_id: int, target_id: int) -> bool:
    try:
        member=await bot.get_chat_member(chat_id,target_id)
    except (TelegramBadRequest, TelegramForbiddenError):
        return False
    return member.status in (ChatMemberStatus.CREATOR,ChatMemberStatus.ADMINISTRATOR)

async def queue_pending_mute(db, message: Message, target: Target, reason: str, until):
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO pending_mutes(chat_id,user_id,reason,moderator_id,expires_at)
               VALUES($1,$2,$3,$4,$5)
               ON CONFLICT(chat_id,user_id) DO UPDATE SET reason=EXCLUDED.reason,
                 moderator_id=EXCLUDED.moderator_id,expires_at=EXCLUDED.expires_at,created_at=NOW()""",
            message.chat.id, target.id, reason, message.from_user.id, until
        )
    await db.log(message.from_user.id, "mute_queued", message.chat.id, target.id,
                 {"reason": reason, "expires_at": until.isoformat() if until else None})

async def record(db,message,target_id,kind,reason,until=None):
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO punishments(chat_id,user_id,kind,reason,moderator_id,expires_at)
               VALUES($1,$2,$3,$4,$5,$6)""",
            message.chat.id,target_id,kind,reason,message.from_user.id,until)
    await db.log(message.from_user.id,kind,message.chat.id,target_id,
                 {"reason":reason,"expires_at":until.isoformat() if until else None})

async def deactivate(db,chat_id,user_id,kind):
    async with db.pool.acquire() as conn:
        await conn.execute("""UPDATE punishments SET active=FALSE
            WHERE chat_id=$1 AND user_id=$2 AND kind=$3 AND active=TRUE""",chat_id,user_id,kind)

@router.message(Command("warn"))
async def warn(m:Message,db):
    if not await allowed(m,db,"warn"): return
    t, rest=await resolve_target(m,db,split_args(m))
    if not t:return
    reason=" ".join(rest) or "Причина не указана"
    await record(db,m,t.id,"warn",reason)
    async with db.pool.acquire() as c:
        n=await c.fetchval("""SELECT COUNT(*) FROM punishments WHERE chat_id=$1 AND user_id=$2
            AND kind='warn' AND active=TRUE""",m.chat.id,t.id)
    await m.answer(f"⚠️ Предупреждение выдано {t.mention}. Активных: <b>{n}</b>.\nПричина: {html.escape(reason)}")

@router.message(Command("warnings"))
async def warnings(m:Message,db):
    if not await allowed(m,db,"warn"):return
    t, _=await resolve_target(m,db,split_args(m))
    if not t:return
    async with db.pool.acquire() as c:
        rows=await c.fetch("""SELECT id,reason,created_at FROM punishments WHERE chat_id=$1 AND user_id=$2
            AND kind='warn' AND active=TRUE ORDER BY id DESC LIMIT 20""",m.chat.id,t.id)
    if not rows:
        await m.answer(f"У {t.mention} активных предупреждений нет.");return
    await m.answer(f"<b>Предупреждения {t.mention}:</b>\n"+"\n".join(
        f"#{r['id']} — {html.escape(r['reason'])} ({r['created_at']:%d.%m.%Y %H:%M})" for r in rows))

@router.message(Command("unwarn"))
async def unwarn(m:Message,db):
    if not await allowed(m,db,"warn"):return
    t, rest=await resolve_target(m,db,split_args(m))
    if not t:return
    if not rest or not rest[0].isdigit():
        await m.answer("Использование: /unwarn @username ID_предупреждения (или ответом: /unwarn ID)");return
    warning_id=int(rest[0])
    async with db.pool.acquire() as c:
        result=await c.execute("""UPDATE punishments SET active=FALSE WHERE id=$1 AND chat_id=$2
            AND user_id=$3 AND kind='warn' AND active=TRUE""",warning_id,m.chat.id,t.id)
    if result.endswith(" 0"):
        await m.answer("Предупреждение не найдено.")
    else:
        await db.log(m.from_user.id,"unwarn",m.chat.id,t.id,{"warning_id":warning_id})
        await m.answer(f"Предупреждение #{warning_id} снято у {t.mention}.")

@router.message(Command("mute"))
async def mute(m:Message,db,bot:Bot):
    if not await allowed(m,db,"mute"):return
    t, rest=await resolve_target(m,db,split_args(m))
    if not t:return
    try:
        seconds,reason=parse_duration(" ".join(rest))
        if await protected_target(bot,m.chat.id,t.id):
            await m.answer("Нельзя ограничить администратора или создателя.");return
        until=datetime.now(timezone.utc)+timedelta(seconds=seconds) if seconds else None
        try:
            member=await bot.get_chat_member(m.chat.id,t.id)
            absent=member.status in (ChatMemberStatus.LEFT,ChatMemberStatus.KICKED)
        except (TelegramBadRequest, TelegramForbiddenError):
            absent=True
        if absent:
            await queue_pending_mute(db,m,t,reason,until)
            await m.answer(f"🕒 Отложенный мут сохранён для {t.mention}. Он автоматически применится при вступлении"
                           +(f" на оставшееся время ({seconds//60} мин. от момента выдачи)." if seconds else " бессрочно.")
                           + f" Причина: {html.escape(reason)}")
            return
        await bot.restrict_chat_member(m.chat.id,t.id,ChatPermissions(can_send_messages=False),until_date=until)
        await record(db,m,t.id,"mute",reason,until)
        await m.answer(f"🔇 Мут выдан {t.mention}"+(f" на {seconds//60} мин." if seconds else " бессрочно.")+f" Причина: {html.escape(reason)}")
    except ValueError as e: await m.answer(str(e))
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Telegram отклонил мут: {html.escape(str(e))}")

@router.message(Command("unmute"))
async def unmute(m:Message,db,bot:Bot):
    if not await allowed(m,db,"mute"):return
    t,_=await resolve_target(m,db,split_args(m))
    if not t:return
    try:
        chat=await bot.get_chat(m.chat.id)
        permissions=chat.permissions or ChatPermissions(can_send_messages=True,can_send_audios=True,
            can_send_documents=True,can_send_photos=True,can_send_videos=True,can_send_video_notes=True,
            can_send_voice_notes=True,can_send_polls=True,can_send_other_messages=True,
            can_add_web_page_previews=True)
        await bot.restrict_chat_member(m.chat.id,t.id,permissions)
        async with db.pool.acquire() as conn:
            await conn.execute("DELETE FROM pending_mutes WHERE chat_id=$1 AND user_id=$2",m.chat.id,t.id)
        await deactivate(db,m.chat.id,t.id,"mute")
        await db.log(m.from_user.id,"unmute",m.chat.id,t.id)
        await m.answer(f"🔊 Ограничения сняты у {t.mention}. Учти: восстановлены общие права группы.")
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Не удалось снять мут: {html.escape(str(e))}")

@router.message(Command("ban"))
async def ban(m:Message,db,bot:Bot):
    if not await allowed(m,db,"ban"):return
    t, rest=await resolve_target(m,db,split_args(m))
    if not t:return
    try:
        seconds,reason=parse_duration(" ".join(rest))
        if await protected_target(bot,m.chat.id,t.id):
            await m.answer("Нельзя заблокировать администратора или создателя.");return
        until=datetime.now(timezone.utc)+timedelta(seconds=seconds) if seconds else None
        await bot.ban_chat_member(m.chat.id,t.id,until_date=until)
        await record(db,m,t.id,"ban",reason,until)
        await m.answer(f"⛔ {t.mention} заблокирован. Причина: {html.escape(reason)}")
    except ValueError as e: await m.answer(str(e))
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Telegram отклонил бан: {html.escape(str(e))}")

@router.message(Command("unban"))
async def unban(m:Message,db,bot:Bot):
    if not await allowed(m,db,"unban"):return
    t,_=await resolve_target(m,db,split_args(m))
    if not t:return
    try:
        await bot.unban_chat_member(m.chat.id,t.id,only_if_banned=True)
        await deactivate(db,m.chat.id,t.id,"ban")
        await db.log(m.from_user.id,"unban",m.chat.id,t.id)
        await m.answer(f"✅ Блокировка {t.mention} снята.")
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Не удалось снять бан: {html.escape(str(e))}")

@router.message(Command("kick"))
async def kick(m:Message,db,bot:Bot):
    if not await allowed(m,db,"kick"):return
    t, rest=await resolve_target(m,db,split_args(m))
    if not t:return
    try:
        if await protected_target(bot,m.chat.id,t.id):
            await m.answer("Нельзя исключить администратора или создателя.");return
        await bot.ban_chat_member(m.chat.id,t.id)
        await bot.unban_chat_member(m.chat.id,t.id,only_if_banned=True)
        reason=" ".join(rest) or "Причина не указана"
        await record(db,m,t.id,"kick",reason)
        await m.answer(f"👢 {t.mention} исключён. Причина: {html.escape(reason)}")
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Не удалось исключить: {html.escape(str(e))}")

@router.message(Command("modlog"))
async def modlog(m:Message,db):
    if not await allowed(m,db,"moderation.manage"):return
    async with db.pool.acquire() as c:
        rows=await c.fetch("""SELECT actor_id,target_id,action,created_at FROM moderation_log
            WHERE chat_id=$1 ORDER BY id DESC LIMIT 20""",m.chat.id)
    if not rows:
        await m.answer("Журнал пуст.");return
    await m.answer("<b>Журнал модерации</b>\n"+"\n".join(
        f"{r['created_at']:%d.%m %H:%M} — {html.escape(r['action'])} — <a href=\"tg://user?id={r['actor_id']}\">модератор</a> → "+
        (f"<a href=\"tg://user?id={r['target_id']}\">пользователь</a>" if r['target_id'] else "—")
        for r in rows))

@router.message(Command("userinfo"))
async def userinfo(m:Message,db,bot:Bot):
    if not await allowed(m,db,"moderation.manage"):return
    t,_=await resolve_target(m,db,split_args(m))
    if not t:return
    try:
        member=await bot.get_chat_member(m.chat.id,t.id)
        status={
            ChatMemberStatus.CREATOR:"Создатель",
            ChatMemberStatus.ADMINISTRATOR:"Администратор",
            ChatMemberStatus.MEMBER:"Участник",
            ChatMemberStatus.RESTRICTED:"Ограничен",
            ChatMemberStatus.LEFT:"Не состоит в чате",
            ChatMemberStatus.KICKED:"Заблокирован"
        }.get(member.status,str(member.status))
        async with db.pool.acquire() as conn:
            warns=await conn.fetchval("""SELECT COUNT(*) FROM punishments
                WHERE chat_id=$1 AND user_id=$2 AND kind='warn' AND active=TRUE""",m.chat.id,t.id)
            recent=await conn.fetch("""SELECT kind,reason,created_at FROM punishments
                WHERE chat_id=$1 AND user_id=$2 ORDER BY id DESC LIMIT 5""",m.chat.id,t.id)
        recent_text="\\n".join(f"• {html.escape(r['kind'])}: {html.escape(r['reason'])} ({r['created_at']:%d.%m.%Y})" for r in recent) or "Нет"
        username=f"\\nUsername: @{html.escape(t.username)}" if t.username else ""
        await m.answer(
            f"<b>Информация о пользователе</b>\\n"
            f"Профиль: {t.mention}\\nID: <code>{t.id}</code>{username}\\n"
            f"Статус: <b>{status}</b>\\nАктивных предупреждений: <b>{warns}</b>\\n"
            f"<b>Последние наказания:</b>\\n{recent_text}"
        )
    except (TelegramBadRequest,TelegramForbiddenError) as e:
        await m.answer(f"Не удалось получить сведения: {html.escape(str(e))}")


@router.chat_member()
async def apply_queued_mute(event: ChatMemberUpdated, db, bot: Bot):
    """Apply a saved mute when a previously absent user joins this chat."""
    if event.chat.type == "private":
        return
    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status
    joined = new_status in (ChatMemberStatus.MEMBER, ChatMemberStatus.RESTRICTED)
    was_absent = old_status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED)
    if not (joined and was_absent):
        return
    user_id = event.new_chat_member.user.id
    async with db.pool.acquire() as conn:
        pending = await conn.fetchrow(
            "SELECT reason,moderator_id,expires_at FROM pending_mutes WHERE chat_id=$1 AND user_id=$2",
            event.chat.id, user_id
        )
        if not pending:
            return
        if pending["expires_at"] and pending["expires_at"] <= datetime.now(timezone.utc):
            await conn.execute("DELETE FROM pending_mutes WHERE chat_id=$1 AND user_id=$2",event.chat.id,user_id)
            return
    try:
        await bot.restrict_chat_member(
            event.chat.id, user_id,
            ChatPermissions(can_send_messages=False),
            until_date=pending["expires_at"]
        )
    except (TelegramBadRequest, TelegramForbiddenError):
        return
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO punishments(chat_id,user_id,kind,reason,moderator_id,expires_at)
               VALUES($1,$2,'mute',$3,$4,$5)""",
            event.chat.id,user_id,pending["reason"],pending["moderator_id"],pending["expires_at"]
        )
        await conn.execute("DELETE FROM pending_mutes WHERE chat_id=$1 AND user_id=$2",event.chat.id,user_id)
    await db.log(pending["moderator_id"],"queued_mute_applied",event.chat.id,user_id,
                 {"reason":pending["reason"]})
