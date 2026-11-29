from aiogram import Router
from aiogram.filters import CommandStart, Command
from aiogram.types import Message

router = Router()

@router.message(CommandStart())
async def start(message: Message, db):
    owner_id = await db.get_owner()
    await message.answer(
        "🛡 <b>Moderation Bot</b>\n\n"
        "Бот запущен. Внутренний владелец системы: "
        f"<code>{owner_id}</code>.\n"
        "Команда /panel — панель управления."
    )

@router.message(Command("panel"))
async def panel(message: Message, db):
    if not await db.is_owner(message.from_user.id):
        await message.answer("У вас нет доступа к панели владельца.")
        return
    await message.answer(
        "⚙️ <b>Панель владельца</b>\n\n"
        "Доступные команды:\n"
        "/owner — текущий владелец\n"
        "/transfer_owner ID — предложить передачу владения"
    )
