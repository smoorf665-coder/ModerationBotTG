import secrets

from aiogram import Router, Bot
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

router = Router()


@router.message(Command("owner"))
async def owner_info(m: Message, db):
    await m.answer(f"Внутренний владелец: <code>{await db.get_owner()}</code>")


async def finish_transfer(db, target_user_id: int, token: str):
    """Atomically accept a pending ownership transfer using its private deep-link token."""
    async with db.pool.acquire() as conn:
        async with conn.transaction():
            request = await conn.fetchrow(
                """SELECT * FROM owner_transfer
                   WHERE token=$1 AND to_user=$2 AND status='pending'
                     AND expires_at > NOW()
                   FOR UPDATE""",
                token, target_user_id,
            )
            if not request:
                return "invalid", None

            previous_owner = await conn.fetchval(
                "SELECT telegram_id FROM bot_owner WHERE id=1 FOR UPDATE"
            )
            if previous_owner != request["from_user"]:
                await conn.execute(
                    "UPDATE owner_transfer SET status='cancelled' WHERE id=$1",
                    request["id"],
                )
                return "owner_changed", previous_owner

            owner_role_id = await conn.fetchval("SELECT id FROM roles WHERE name='owner'")
            deputy_role_id = await conn.fetchval("SELECT id FROM roles WHERE name='deputy'")
            if owner_role_id is None or deputy_role_id is None:
                raise RuntimeError("System roles owner/deputy are missing")

            await conn.execute(
                "UPDATE bot_owner SET telegram_id=$1, changed_at=NOW() WHERE id=1",
                target_user_id,
            )
            await conn.execute(
                "DELETE FROM user_roles WHERE telegram_id = ANY($1::bigint[])",
                [previous_owner, target_user_id],
            )
            await conn.execute(
                """INSERT INTO user_roles(telegram_id, role_id, assigned_by)
                   VALUES($1, $2, $3) ON CONFLICT(telegram_id, role_id) DO NOTHING""",
                previous_owner, deputy_role_id, target_user_id,
            )
            await conn.execute(
                """INSERT INTO user_roles(telegram_id, role_id, assigned_by)
                   VALUES($1, $2, $3) ON CONFLICT(telegram_id, role_id) DO NOTHING""",
                target_user_id, owner_role_id, previous_owner,
            )
            await conn.execute(
                "UPDATE owner_transfer SET status='accepted' WHERE id=$1",
                request["id"],
            )
            await conn.execute(
                """INSERT INTO moderation_log(actor_id, target_id, action, details)
                   VALUES($1, $2, 'owner_transferred',
                          jsonb_build_object('transfer_id', $3))""",
                previous_owner, target_user_id, request["id"],
            )
            return "accepted", previous_owner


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

    token = secrets.token_urlsafe(32)
    async with db.pool.acquire() as conn:
        transfer_id = await conn.fetchval(
            """INSERT INTO owner_transfer(from_user, to_user, status, expires_at, token)
               VALUES($1, $2, 'pending', NOW() + INTERVAL '24 hours', $3)
               RETURNING id""",
            m.from_user.id, target_id, token,
        )

    try:
        me = await bot.get_me()
        if not me.username:
            raise RuntimeError("У бота не задан username")
        link = f"https://t.me/{me.username}?start=owner_{token}"
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="👑 Принять права владельца", url=link)
        ]])
        await bot.send_message(
            target_id,
            "👑 <b>Тебе предложена передача владения ботом lemochik.</b>\n\n"
            "Нажми кнопку ниже, открой бота и подтверди действие. "
            "Ссылка одноразовая и действует 24 часа.",
            reply_markup=keyboard,
        )
    except (TelegramBadRequest, TelegramForbiddenError, RuntimeError):
        async with db.pool.acquire() as conn:
            await conn.execute(
                "UPDATE owner_transfer SET status='cancelled' WHERE id=$1 AND status='pending'",
                transfer_id,
            )
        await m.answer(
            "Не удалось отправить ссылку. Получатель должен сначала открыть личный чат "
            "с ботом и нажать /start. После этого повтори команду."
        )
        return

    await m.answer(
        f"Ссылка на подтверждение отправлена пользователю <code>{target_id}</code>. "
        "Передача произойдёт только после нажатия кнопки получателем."
    )


@router.message(CommandStart(deep_link=True))
async def accept_owner_link(m: Message, db, bot: Bot):
    parts = (m.text or "").split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""
    if not payload.startswith("owner_"):
        owner = await db.get_owner()
        await m.answer(
            "🛡 <b>lemochik · moderation</b>\\n\\n"
            "Бот запущен. Владелец: <code>" + str(owner) + "</code>.\\n"
            "Команды: /help · Панель: /panel"
        )
        return
    token = payload.removeprefix("owner_")
    if not token or len(token) > 64:
        await m.answer("Ссылка подтверждения некорректна.")
        return

    status, previous_owner = await finish_transfer(db, m.from_user.id, token)
    if status == "invalid":
        await m.answer("Эта ссылка недействительна, уже использована или срок её действия истёк.")
        return
    if status == "owner_changed":
        await m.answer("Передача отменена: текущий владелец уже изменился.")
        return

    await m.answer(
        "✅ <b>Передача подтверждена!</b> Теперь ты владелец lemochik, "
        "а прежний владелец назначен заместителем."
    )
    try:
        await bot.send_message(
            previous_owner,
            f"Передача владения подтверждена пользователем {m.from_user.id}. Теперь ты заместитель.",
        )
    except (TelegramBadRequest, TelegramForbiddenError):
        pass


@router.message(Command("accept_owner"))
async def accept_legacy(m: Message, db, bot: Bot):
    parts = (m.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await m.answer("Используй ссылку из личного сообщения бота для подтверждения передачи.")
        return
    transfer_id = int(parts[1])
    async with db.pool.acquire() as conn:
        token = await conn.fetchval(
            """SELECT token FROM owner_transfer
               WHERE id=$1 AND to_user=$2 AND status='pending' AND expires_at > NOW()""",
            transfer_id, m.from_user.id,
        )
    if not token:
        await m.answer("Заявка не найдена, уже обработана или истекла.")
        return
    status, previous_owner = await finish_transfer(db, m.from_user.id, token)
    if status != "accepted":
        await m.answer("Не удалось подтвердить передачу: заявка недействительна или владелец изменился.")
        return
    await m.answer("✅ Передача подтверждена. Теперь ты владелец lemochik, а прежний владелец — заместитель.")
    try:
        await bot.send_message(previous_owner, f"Передача владения подтверждена пользователем {m.from_user.id}. Теперь ты заместитель.")
    except (TelegramBadRequest, TelegramForbiddenError):
        pass
