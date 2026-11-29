from aiogram import Router, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

router = Router()

def panel_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛡 Модерация", callback_data="panel:moderation")],
        [InlineKeyboardButton(text="👑 Владелец", callback_data="panel:owner"),
         InlineKeyboardButton(text="📋 Журнал", callback_data="panel:log")],
        [InlineKeyboardButton(text="❔ Помощь", callback_data="panel:help")]
    ])

@router.message(CommandStart())
async def start(message: Message, db):
    owner_id = await db.get_owner()
    await message.answer(
        "🛡 <b>FrostyVibe Moderation</b>\n\n"
        "Бот запущен. Внутренний владелец: "
        f"<code>{owner_id}</code>.\n"
        "Открой /panel для управления и /help для списка команд."
    )

@router.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "<b>Команды модерации</b>\n"
        "/warn причина — предупреждение (ответом)\n"
        "/warnings — список предупреждений (ответом)\n"
        "/unwarn ID — снять предупреждение (ответом)\n"
        "/mute 10m причина — мут (ответом)\n"
        "/unmute — снять мут (ответом)\n"
        "/ban 1d причина — бан (ответом)\n"
        "/unban — разбан (ответом)\n"
        "/kick причина — исключить (ответом)\n"
        "/modlog — журнал действий"
    )

@router.message(Command("panel"))
async def panel(message: Message, db):
    if not await db.is_owner(message.from_user.id):
        await message.answer("Панель владельца доступна только внутреннему владельцу. Для модерации используйте команды.")
        return
    await message.answer("⚙️ <b>Панель FrostyVibe</b>\nВыберите раздел:", reply_markup=panel_keyboard())

@router.callback_query(F.data.startswith("panel:"))
async def panel_callbacks(callback: CallbackQuery, db):
    if not await db.is_owner(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    section = callback.data.split(":", 1)[1]
    if section == "moderation":
        text = "Команды: /warn, /warnings, /unwarn, /mute, /unmute, /ban, /unban, /kick"
    elif section == "owner":
        text = f"Внутренний владелец: <code>{await db.get_owner()}</code>\nПередача: /transfer_owner TELEGRAM_ID"
    elif section == "log":
        text = "Журнал группы: используйте /modlog в группе."
    else:
        text = "Бот управляет предупреждениями, мутами, банами и киками. Все действия записываются в журнал."
    await callback.message.edit_text(text, reply_markup=panel_keyboard())
    await callback.answer()
