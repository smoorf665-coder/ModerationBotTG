from aiogram import Router, Bot
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.exceptions import TelegramBadRequest

router=Router()

@router.message(Command("owner"))
async def owner_info(m:Message,db):
    await m.answer(f"Внутренний владелец: <code>{await db.get_owner()}</code>")

@router.message(Command("transfer_owner"))
async def transfer(m:Message,db,bot:Bot):
    if not await db.is_owner(m.from_user.id):
        await m.answer("Только владелец может передавать управление.");return
    p=(m.text or "").split()
    if len(p)!=2 or not p[1].isdigit():
        await m.answer("Использование: /transfer_owner TELEGRAM_ID");return
    target=int(p[1])
    if target==m.from_user.id:
        await m.answer("Вы уже владелец.");return
    async with db.pool.acquire() as c:
        transfer_id=await c.fetchval("""INSERT INTO owner_transfer(from_user,to_user,status,expires_at)
            VALUES($1,$2,'pending',NOW()+INTERVAL '24 hours') RETURNING id""",m.from_user.id,target)
    try:
        await bot.send_message(target,f"Вам предложена передача управления (заявка #{transfer_id}).\nПодтвердите: /accept_owner {transfer_id}")
        await m.answer("Запрос отправлен. Получатель должен подтвердить его в личном чате.")
    except TelegramBadRequest:
        await m.answer("Не удалось написать получателю. Сначала он должен открыть чат с ботом и нажать /start.")

@router.message(Command("accept_owner"))
async def accept(m:Message,db):
    p=(m.text or "").split()
    if len(p)!=2 or not p[1].isdigit():
        await m.answer("Использование: /accept_owner ID_ЗАЯВКИ");return
    async with db.pool.acquire() as c:
        async with c.transaction():
            req=await c.fetchrow("""SELECT * FROM owner_transfer WHERE id=$1 AND to_user=$2
                AND status='pending' AND expires_at>NOW() FOR UPDATE""",int(p[1]),m.from_user.id)
            if not req:
                await m.answer("Заявка не найдена или истекла.");return
            current=await c.fetchval("SELECT telegram_id FROM bot_owner WHERE id=1 FOR UPDATE")
            if current!=req["from_user"]:
                await c.execute("UPDATE owner_transfer SET status='cancelled' WHERE id=$1",req["id"])
                await m.answer("Передача отменена: владелец уже изменился.");return
            owner_role=await c.fetchval("SELECT id FROM roles WHERE name='owner'")
            deputy=await c.fetchval("SELECT id FROM roles WHERE name='deputy'")
            await c.execute("UPDATE bot_owner SET telegram_id=$1,changed_at=NOW() WHERE id=1",m.from_user.id)
            await c.execute("""INSERT INTO user_roles(telegram_id,role_id,assigned_by) VALUES($1,$2,$3)
                ON CONFLICT(telegram_id) DO UPDATE SET role_id=$2,assigned_by=$3,assigned_at=NOW()""",
                current,deputy,m.from_user.id)
            await c.execute("""INSERT INTO user_roles(telegram_id,role_id,assigned_by) VALUES($1,$2,$3)
                ON CONFLICT(telegram_id) DO UPDATE SET role_id=$2,assigned_by=$3,assigned_at=NOW()""",
                m.from_user.id,owner_role,current)
            await c.execute("UPDATE owner_transfer SET status='accepted' WHERE id=$1",req["id"])
            await c.execute("""INSERT INTO moderation_log(actor_id,target_id,action,details)
                VALUES($1,$2,'owner_transferred',jsonb_build_object('transfer_id',$3))""",
                current,m.from_user.id,req["id"])
    await m.answer("✅ Вы подтвердили передачу. Теперь вы внутренний владелец.")
