import html
from datetime import datetime, timedelta, timezone
from aiogram import Router, Bot, F
from aiogram.filters import Command
from aiogram.types import Message, ChatPermissions
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

router = Router()
PERMISSION = {"warn":"warn","warnings":"warn","unwarn":"warn","mute":"mute","unmute":"mute",
              "ban":"ban","unban":"unban","kick":"kick","modlog":"moderation.manage"}

async def allowed(message: Message, db, permission: str) -> bool:
    if message.chat.type == "private":
        await message.answer("Эту команду нужно использовать в группе.")
        return False
    if not await db.has_permission(message.from_user.id, permission):
        await message.answer("⛔ Недостаточно прав.")
        return False
    return True

async def target_from_reply(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer("Ответьте на сообщение участника этой командой.")
        return None
    target = message.reply_to_message.from_user
    if target.is_bot or target.id == message.from_user.id:
        await message.answer("Нельзя применить это действие к боту или самому себе.")
        return None
    return target

def args(message: Message) -> str:
    p=(message.text or "").split(maxsplit=1)
    return p[1].strip() if len(p)>1 else ""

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
    member=await bot.get_chat_member(chat_id,target_id)
    return member.status in (ChatMemberStatus.CREATOR,ChatMemberStatus.ADMINISTRATOR)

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
    t=await target_from_reply(m)
    if not t:return
    reason=html.escape(args(m) or "Причина не указана")
    await record(db,m,t.id,"warn",args(m) or "Причина не указана")
    async with db.pool.acquire() as c:
        n=await c.fetchval("""SELECT COUNT(*) FROM punishments WHERE chat_id=$1 AND user_id=$2
            AND kind='warn' AND active=TRUE""",m.chat.id,t.id)
    await m.answer(f"⚠️ Предупреждение выдано <a href=\"tg://user?id={t.id}\">{html.escape(t.full_name)}</a>. Активных: <b>{n}</b>.\nПричина: {reason}")

@router.message(Command("warnings"))
async def warnings(m:Message,db):
    if not await allowed(m,db,"warn"):return
    t=await target_from_reply(m)
    if not t:return
    async with db.pool.acquire() as c:
        rows=await c.fetch("""SELECT id,reason,created_at FROM punishments WHERE chat_id=$1 AND user_id=$2
            AND kind='warn' AND active=TRUE ORDER BY id DESC LIMIT 20""",m.chat.id,t.id)
    if not rows:
        await m.answer("Активных предупреждений нет.");return
    await m.answer("<b>Предупреждения:</b>\n"+"\n".join(
        f"#{r['id']} — {html.escape(r['reason'])} ({r['created_at']:%d.%m.%Y %H:%M})" for r in rows))

@router.message(Command("unwarn"))
async def unwarn(m:Message,db):
    if not await allowed(m,db,"warn"):return
    t=await target_from_reply(m)
    if not t:return
    raw=args(m)
    if not raw.isdigit():
        await m.answer("Использование: /unwarn ID (ответом на сообщение пользователя)");return
    async with db.pool.acquire() as c:
        result=await c.execute("""UPDATE punishments SET active=FALSE WHERE id=$1 AND chat_id=$2
            AND user_id=$3 AND kind='warn' AND active=TRUE""",int(raw),m.chat.id,t.id)
    if result.endswith(" 0"):
        await m.answer("Предупреждение не найдено.")
    else:
        await db.log(m.from_user.id,"unwarn",m.chat.id,t.id,{"warning_id":int(raw)})
        await m.answer("Предупреждение снято.")

@router.message(Command("mute"))
async def mute(m:Message,db,bot:Bot):
    if not await allowed(m,db,"mute"):return
    t=await target_from_reply(m)
    if not t:return
    try:
        seconds,reason=parse_duration(args(m))
        if await protected_target(bot,m.chat.id,t.id):
            await m.answer("Нельзя ограничить администратора или создателя.");return
        until=datetime.now(timezone.utc)+timedelta(seconds=seconds) if seconds else None
        await bot.restrict_chat_member(m.chat.id,t.id,ChatPermissions(can_send_messages=False),until_date=until)
        await record(db,m,t.id,"mute",reason,until)
        await m.answer("🔇 Мут выдан"+(f" на {seconds//60} мин." if seconds else " бессрочно.")+f" Причина: {html.escape(reason)}")
    except ValueError as e: await m.answer(str(e))
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Telegram отклонил мут: {html.escape(str(e))}")

@router.message(Command("unmute"))
async def unmute(m:Message,db,bot:Bot):
    if not await allowed(m,db,"mute"):return
    t=await target_from_reply(m)
    if not t:return
    try:
        chat=await bot.get_chat(m.chat.id)
        permissions=chat.permissions or ChatPermissions(can_send_messages=True,can_send_audios=True,
            can_send_documents=True,can_send_photos=True,can_send_videos=True,can_send_video_notes=True,
            can_send_voice_notes=True,can_send_polls=True,can_send_other_messages=True,
            can_add_web_page_previews=True)
        await bot.restrict_chat_member(m.chat.id,t.id,permissions)
        await deactivate(db,m.chat.id,t.id,"mute")
        await db.log(m.from_user.id,"unmute",m.chat.id,t.id)
        await m.answer("🔊 Ограничения сняты. Учти: восстановлены общие права группы.")
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Не удалось снять мут: {html.escape(str(e))}")

@router.message(Command("ban"))
async def ban(m:Message,db,bot:Bot):
    if not await allowed(m,db,"ban"):return
    t=await target_from_reply(m)
    if not t:return
    try:
        seconds,reason=parse_duration(args(m))
        if await protected_target(bot,m.chat.id,t.id):
            await m.answer("Нельзя заблокировать администратора или создателя.");return
        until=datetime.now(timezone.utc)+timedelta(seconds=seconds) if seconds else None
        await bot.ban_chat_member(m.chat.id,t.id,until_date=until)
        await record(db,m,t.id,"ban",reason,until)
        await m.answer(f"⛔ Пользователь заблокирован. Причина: {html.escape(reason)}")
    except ValueError as e: await m.answer(str(e))
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Telegram отклонил бан: {html.escape(str(e))}")

@router.message(Command("unban"))
async def unban(m:Message,db,bot:Bot):
    if not await allowed(m,db,"unban"):return
    t=await target_from_reply(m)
    if not t:return
    try:
        await bot.unban_chat_member(m.chat.id,t.id,only_if_banned=True)
        await deactivate(db,m.chat.id,t.id,"ban")
        await db.log(m.from_user.id,"unban",m.chat.id,t.id)
        await m.answer("✅ Блокировка снята.")
    except (TelegramBadRequest,TelegramForbiddenError) as e: await m.answer(f"Не удалось снять бан: {html.escape(str(e))}")

@router.message(Command("kick"))
async def kick(m:Message,db,bot:Bot):
    if not await allowed(m,db,"kick"):return
    t=await target_from_reply(m)
    if not t:return
    try:
        if await protected_target(bot,m.chat.id,t.id):
            await m.answer("Нельзя исключить администратора или создателя.");return
        await bot.ban_chat_member(m.chat.id,t.id)
        await bot.unban_chat_member(m.chat.id,t.id,only_if_banned=True)
        await record(db,m,t.id,"kick",args(m) or "Причина не указана")
        await m.answer("👢 Пользователь исключён.")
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
        f"{r['created_at']:%d.%m %H:%M} — {html.escape(r['action'])} — {r['actor_id']} → {r['target_id'] or '—'}"
        for r in rows))
