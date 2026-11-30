from aiogram import Router, Bot
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

router = Router()


@router.message(Command("owner"))
async def owner_info(m: Message, db):
    await m.answer(f"Внутренний владелец: <code>{await db.get_owner()}</code>")


@router.message(Command("transfer_owner"))
async def transfer(m: Message, db, bot: Bot):
    if not await db.is_owner(m.from_user.id):
        await m.answer("Только текущий владелец может передавать управление.")
        return
    parts = (m.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await m.answer("Использование: /transfer_owner TELEGRAM_ID")
        return
    target_id = int(parts[1])
    if target_id <= 0 or target_id == m.from_user.id:
        await m.answer("Укажи корректный Telegram ID другого пользователя.")
        return

    async with db.pool.acquire() as conn:
        transfer_id = await conn.fetchval(
            """INSERT INTO owner_transfer(from_user, to_user, status, expires_at)
               VALUES($1, $2, 'pending', NOW() + INTERVAL '24 hours')
               RETURNING id""",
            m.from_user.id, target_id,
        )
    try:
        await bot.send_message(
            target_id,
            "👑 Тебе предложена передача владения ботом lemochik.\n"
            f"Заявка №{transfer_id}. Для подтверждения отправь /accept_owner {transfer_id}",
        )
    except (TelegramBadRequest, TelegramForbiddenError):
        async with db.pool.acquire() as conn:
            await conn.execute(
                "UPDATE owner_transfer SET status='cancelled' WHERE id=$1 AND status='pending'",
                transfer_id,
            )
        await m.answer(
            "Не удалось написать получателю. Пусть он сначала откроет личный чат "
            "с ботом и нажмёт /start, затем повтори команду."
        )
        return
    await m.answer(
        f"Запрос №{transfer_id} отправлен пользователю <code>{target_id}</code>. "
        "Передача завершится только после подтверждения получателем."
    )


@router.message(Command("accept_owner"))
async def accept(m: Message, db, bot: Bot):
    parts = (m.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await m.answer("Использование: /accept_owner ID_ЗАЯВКИ")
        return
    transfer_id = int(parts[1])
    previous_owner = None

    async with db.pool.acquire() as conn:
        async with conn.transaction():
            request = await conn.fetchrow(
                """SELECT * FROM owner_transfer
                   WHERE id=$1 AND to_user=$2 AND status='pending'
                     AND expires_at > NOW()
                   FOR UPDATE""",
                transfer_id, m.from_user.id,
            )
            if not request:
                await m.answer("Заявка не найдена, уже обработана или истекла.")
                return

            previous_owner = await conn.fetchval(
                "SELECT telegram_id FROM bot_owner WHERE id=1 FOR UPDATE"
            )
            if previous_owner != request["from_user"]:
                await conn.execute(
                    "UPDATE owner_transfer SET status='cancelled' WHERE id=$1",
                    transfer_id,
                )
                await m.answer("Передача отменена: текущий владелец уже изменился.")
                return

            owner_role_id = await conn.fetchval("SELECT id FROM roles WHERE name='owner'")
            deputy_role_id = await conn.fetchval("SELECT id FROM roles WHERE name='deputy'")
            if owner_role_id is None or deputy_role_id is None:
                raise RuntimeError("System roles owner/deputy are missing")

            # bot_owner is authoritative; explicitly replace both users' role sets.
            await conn.execute(
                "UPDATE bot_owner SET telegram_id=$1, changed_at=NOW() WHERE id=1",
                m.from_user.id,
            )
            await conn.execute(
                "DELETE FROM user_roles WHERE telegram_id = ANY($1::bigint[])",
                [previous_owner, m.from_user.id],
            )
            await conn.execute(
                """INSERT INTO user_roles(telegram_id, role_id, assigned_by)
                   VALUES($1, $2, $3)
                   ON CONFLICT(telegram_id, role_id) DO NOTHING""",
                previous_owner, deputy_role_id, m.from_user.id,
            )
            await conn.execute(
                """INSERT INTO user_roles(telegram_id, role_id, assigned_by)
                   VALUES($1, $2, $3)
                   ON CONFLICT(telegram_id, role_id) DO NOTHING""",
                m.from_user.id, owner_role_id, previous_owner,
            )
            await conn.execute(
                "UPDATE owner_transfer SET status='accepted' WHERE id=$1",
                transfer_id,
            )
            await conn.execute(
                """INSERT INTO moderation_log(actor_id, target_id, action, details)
                   VALUES($1, $2, 'owner_transferred',
                          jsonb_build_object('transfer_id', $3))""",
                previous_owner, m.from_user.id, transfer_id,
            )

    await m.answer(
        "✅ Передача подтверждена. Теперь ты владелец lemochik, "
        "а прежний владелец назначен заместителем."
    )
    try:
        await bot.send_message(
            previous_owner,
            f"Передача владения подтверждена пользователем {m.from_user.id}. Теперь ты заместитель.",
        )
    except (TelegramBadRequest, TelegramForbiddenError):
        pass
