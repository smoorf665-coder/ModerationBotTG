import json
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

router=Router()
VALID={"warn","mute","ban","unban","kick","moderation.manage","roles.manage","settings.manage"}

@router.message(Command("roles"))
async def list_roles(m:Message,db):
    if not await db.has_permission(m.from_user.id,"roles.manage"):
        await m.answer("⛔ Недостаточно прав.");return
    async with db.pool.acquire() as c:
        rows=await c.fetch("SELECT name,permissions,is_system FROM roles ORDER BY is_system DESC,name")
    await m.answer("<b>Роли</b>\n"+"\n".join(
        f"• <code>{r['name']}</code> — {', '.join(k for k,v in r['permissions'].items() if v)}"
        for r in rows))

@router.message(Command("setrole"))
async def set_role(m:Message,db,bot):
    if not await db.has_permission(m.from_user.id,"roles.manage"):
        await m.answer("⛔ Недостаточно прав.");return
    p=(m.text or "").split()
    if len(p)!=3 or not p[1].isdigit():
        await m.answer("Использование: /setrole TELEGRAM_ID helper|moderator|deputy (владелец назначается только передачей)");return
    user_id=int(p[1]); role_name=p[2].lower()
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
    await m.answer(f"✅ Пользователю {user_id} назначена роль {role_name}.")

@router.message(Command("delrole"))
async def del_role(m:Message,db):
    if not await db.has_permission(m.from_user.id,"roles.manage"):
        await m.answer("⛔ Недостаточно прав.");return
    p=(m.text or "").split()
    if len(p)!=2 or not p[1].isdigit():
        await m.answer("Использование: /delrole TELEGRAM_ID");return
    user_id=int(p[1])
    if user_id==await db.get_owner():
        await m.answer("Нельзя снять роль у владельца.");return
    async with db.pool.acquire() as c:
        result=await c.execute("DELETE FROM user_roles WHERE telegram_id=$1",user_id)
    await db.log(m.from_user.id,"role_removed",m.chat.id,user_id)
    await m.answer("Роль снята." if not result.endswith(" 0") else "У пользователя не было роли.")
