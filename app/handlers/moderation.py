from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.enums import ChatMemberStatus

router = Router()

async def can_moderate(message: Message, db, permission: str) -> bool:
    if await db.is_owner(message.from_user.id):
        return True
    async with db.pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT r.permissions FROM user_roles ur JOIN roles r ON r.id=ur.role_id
               WHERE ur.telegram_id=$1""", message.from_user.id
        )
    return bool(row and (row["permissions"].get("*") or row["permissions"].get(permission)))

@router.message(Command("warn"))
async def warn(message: Message, db):
    if not await can_moderate(message, db, "warn"):
        await message.answer("Недостаточно прав.")
        return
    if not message.reply_to_message:
        await message.answer("Ответьте на сообщение пользователя командой /warn причина")
        return
    reason = " ".join((message.text or "").split()[1:]) or "Причина не указана"
    target = message.reply_to_message.from_user.id
    async with db.pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO punishments(chat_id,user_id,kind,reason,moderator_id)
               VALUES($1,$2,'warn',$3,$4)""",
            message.chat.id, target, reason, message.from_user.id
        )
        count = await conn.fetchval(
            """SELECT COUNT(*) FROM punishments
               WHERE chat_id=$1 AND user_id=$2 AND kind='warn' AND active=TRUE""",
            message.chat.id, target
        )
    await db.log(message.from_user.id, "warn", message.chat.id, target, {"reason": reason})
    await message.answer(f"⚠️ Предупреждение выдано. Всего активных предупреждений: {count}.")
