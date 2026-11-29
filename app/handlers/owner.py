from datetime import timedelta
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

router = Router()

@router.message(Command("owner"))
async def owner_info(message: Message, db):
    owner_id = await db.get_owner()
    await message.answer(f"Внутренний владелец: <code>{owner_id}</code>")

@router.message(Command("transfer_owner"))
async def transfer_owner(message: Message, db, bot: Bot):
    if not await db.is_owner(message.from_user.id):
        await message.answer("Только внутренний владелец может передавать управление.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Использование: /transfer_owner TELEGRAM_ID")
        return
    target_id = int(parts[1])
    if target_id == message.from_user.id:
        await message.answer("Вы уже являетесь владельцем.")
        return
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO owner_transfer(from_user,to_user,status,expires_at)
               VALUES($1,$2,'pending',NOW()+INTERVAL '24 hours')""",
            message.from_user.id, target_id
        )
        transfer_id = await conn.fetchval("SELECT currval(pg_get_serial_sequence('owner_transfer','id'))")
    try:
        await bot.send_message(
            target_id,
            f"Вам предложена передача владения ботом (заявка #{transfer_id}).\n"
            f"Подтвердите: /accept_owner {transfer_id}"
        )
        await message.answer("Запрос отправлен. Новый владелец должен подтвердить его в личном чате с ботом.")
    except TelegramBadRequest:
        await message.answer("Не удалось написать пользователю. Пусть он сначала откроет личный чат с ботом и нажмёт /start.")

@router.message(Command("accept_owner"))
async def accept_owner(message: Message, db):
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Использование: /accept_owner ID_ЗАЯВКИ")
        return
    transfer_id = int(parts[1])
    async with db.pool.acquire() as conn:
        async with conn.transaction():
            transfer = await conn.fetchrow(
                """SELECT * FROM owner_transfer WHERE id=$1 AND to_user=$2
                   AND status='pending' AND expires_at>NOW() FOR UPDATE""",
                transfer_id, message.from_user.id
            )
            if not transfer:
                await message.answer("Заявка не найдена, уже обработана или истекла.")
                return
            current_owner = await conn.fetchval("SELECT telegram_id FROM bot_owner WHERE id=1 FOR UPDATE")
            if current_owner != transfer["from_user"]:
                await conn.execute("UPDATE owner_transfer SET status='cancelled' WHERE id=$1", transfer_id)
                await message.answer("Передача отменена: текущий владелец уже изменился.")
                return
            owner_role = await conn.fetchval("SELECT id FROM roles WHERE name='owner'")
            deputy_role = await conn.fetchval("SELECT id FROM roles WHERE name='deputy'")
            await conn.execute("UPDATE bot_owner SET telegram_id=$1, changed_at=NOW() WHERE id=1", message.from_user.id)
            # The former owner becomes a deputy, so the old wildcard permission is not retained.
            await conn.execute(
                """INSERT INTO user_roles(telegram_id,role_id,assigned_by)
                   VALUES($1,$2,$3) ON CONFLICT(telegram_id) DO UPDATE SET role_id=EXCLUDED.role_id""",
                current_owner, deputy_role, message.from_user.id
            )
            await conn.execute(
                """INSERT INTO user_roles(telegram_id,role_id,assigned_by)
                   VALUES($1,$2,$3) ON CONFLICT(telegram_id) DO UPDATE SET role_id=EXCLUDED.role_id""",
                message.from_user.id, owner_role, current_owner
            )
            await conn.execute("UPDATE owner_transfer SET status='accepted' WHERE id=$1", transfer_id)
            await conn.execute(
                """INSERT INTO moderation_log(actor_id,target_id,action,details)
                   VALUES($1,$2,'owner_transferred',jsonb_build_object('transfer_id',$3))""",
                current_owner, message.from_user.id, transfer_id
            )
    await message.answer("✅ Вы подтвердили передачу. Теперь вы внутренний владелец бота.")
