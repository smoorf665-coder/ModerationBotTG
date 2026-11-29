import html
import re
import json
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

router=Router()
VALID={"warn","mute","ban","unban","kick","moderation.manage","roles.manage","settings.manage"}

async def role_target(m: Message, db, raw: str | None):
    replied = m.reply_to_message.from_user if m.reply_to_message else None
    if replied and not raw:
        return replied.id, replied.full_name
    if not raw:
        await m.answer("Укажи @username/Telegram ID или ответь на сообщение.")
        return None, None
    if raw.isdigit():
        user_id=int(raw)
        async with db.pool.acquire() as c:
            row=await c.fetchrow("SELECT full_name FROM chat_users WHERE chat_id=$1 AND user_id=$2",m.chat.id,user_id)
    elif re.fullmatch(r"@[A-Za-z0-9_]{5,32}",raw):
        async with db.pool.acquire() as c:
            row=await c.fetchrow("SELECT user_id,full_name FROM chat_users WHERE chat_id=$1 AND lower(username)=$2",m.chat.id,raw[1:].lower())
        if row:
            return row["user_id"],row["full_name"]
        await m.answer("Не нашёл @username среди уже замеченных участников. Пусть пользователь напишет в группе.")
        return None,None
    else:
        await m.answer("Нужен @username или числовой Telegram ID.")
        return None,None
    if not row:
        await m.answer("Пользователь не найден в базе этого чата. Пусть напишет в группе или ответь на его сообщение.")
        return None,None
    return user_id,row["full_name"]

@router.message(Command("roles"))
async def list_roles(m:Message,db):
    if not await db.has_permission(m.from_user.id,"roles.manage"):
        await m.answer("⛔ Недостаточно прав.");return
    async with db.pool.acquire() as c:
        rows=await c.fetch("SELECT name,permissions,is_system FROM roles ORDER BY is_system DESC,name")
    await m.answer("<b>Роли</b>\\n"+"\\n".join(
        f"• <code>{r['name']}</code> — {', '.join(k for k,v in r['permissions'].items() if v)}"
        for r in rows))

@router.message(Command("setrole"))
async def set_role(m:Message,db,bot):
    if not await db.has_permission(m.from_user.id,"roles.manage"):
        await m.answer("⛔ Недостаточно прав.");return
    p=(m.text or "").split(maxsplit=2)
    raw=p[1] if len(p)>1 else None
    role_name=p[2].lower() if len(p)>2 else None
    if m.reply_to_message and len(p)==2:
        role_name=p[1].lower()
        raw=None
    if not role_name:
        await m.answer("Использование: /setrole @username helper|moderator|deputy (или ответом: /setrole moderator)");return
    user_id,full_name=await role_target(m,db,raw)
    if not user_id:return
    if role_name=="owner":
        await m.answer("Роль владельца выдаётся только через подтверждённую передачу управления.");return
    if user_id==await db.get_owner():
        await m.answer("Нельзя изменить роль владельца.");return
    async with db.pool.acquire() as c:
        role=await c.fetchrow("SELECT id FROM roles WHERE name=$1",role_name)
        if not role:
            await m.answer("Такой роли нет. Посмотри /roles.");return
        await c.execute("""INSERT INTO user_roles(telegram_id,role_id,assigned_by)
            VALUES($1,$2,$3) ON CONFLICT(telegram_id) DO UPDATE SET role_id=EXCLUDED.role_id,
            assigned_by=EXCLUDED.assigned_by,assigned_at=NOW()""",user_id,role["id"],m.from_user.id)
    await db.log(m.from_user.id,"role_assigned",m.chat.id,user_id,{"role":role_name})
    await m.answer(f'✅ Пользователю <a href="tg://user?id={user_id}">{html.escape(full_name or str(user_id))}</a> назначена роль {html.escape(role_name)}.')

@router.message(Command("delrole"))
async def del_role(m:Message,db):
    if not await db.has_permission(m.from_user.id,"roles.manage"):
        await m.answer("⛔ Недостаточно прав.");return
    p=(m.text or "").split(maxsplit=1)
    raw=p[1] if len(p)>1 else None
    user_id,full_name=await role_target(m,db,raw)
    if not user_id:return
    if user_id==await db.get_owner():
        await m.answer("Нельзя снять роль у владельца.");return
    async with db.pool.acquire() as c:
        result=await c.execute("DELETE FROM user_roles WHERE telegram_id=$1",user_id)
    await db.log(m.from_user.id,"role_removed",m.chat.id,user_id)
    mention=f'<a href="tg://user?id={user_id}">{html.escape(full_name or str(user_id))}</a>'
    await m.answer(f"Роль снята у {mention}." if not result.endswith(" 0") else f"У {mention} не было роли.")
