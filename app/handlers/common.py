import html
from aiogram import Router, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

router=Router()

def keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛡 Модерация",callback_data="p:mod"),
         InlineKeyboardButton(text="👥 Роли",callback_data="p:roles")],
        [InlineKeyboardButton(text="📋 Журнал",callback_data="p:log"),
         InlineKeyboardButton(text="⚙️ Антифлуд",callback_data="p:flood")],
        [InlineKeyboardButton(text="👑 Владелец",callback_data="p:owner"),
         InlineKeyboardButton(text="❔ Помощь",callback_data="p:help")]
    ])

@router.message(CommandStart())
async def start(m:Message,db):
    owner=await db.get_owner()
    await m.answer("🛡 <b>FrostyVibe Moderation</b>\n\n"
        "Бот запущен. Владелец: <code>"+str(owner)+"</code>.\n"
        "Команды: /help · Панель: /panel")

@router.message(Command("help"))
async def help_cmd(m:Message):
    await m.answer(
        "<b>Модерация (ответом, @username или ID)</b>\n"
        "/warn @username причина — предупреждение\n/warnings @username — список предупреждений\n"
        "/unwarn @username ID — снять предупреждение\n/mute @username 10m причина — мут\n"
        "/unmute @username — снять мут\n/ban @username 1d причина — бан\n/unban @username — разбан\n"
        "/kick @username причина — исключить\n/modlog — журнал\n/userinfo @username — карточка пользователя\n\n"
        "<b>Управление</b>\n/roles — роли\n/setrole ID роль — назначить\n"
        "/delrole @username — снять роль\n/antiflood on|off — антифлуд\n"
        "/floodlimit число интервал_сек — порог антифлуда\n"
        "/owner · /transfer_owner ID · /panel\n\n"
        "<b>Защита чата</b>\n"
        "/media photo|video|gif|sticker|voice|videonote|document|audio on|off — ограничения медиа\n"
        "/antiraid on|off — защита от массовых вступлений\n"
        "/antiraid on 8 20 — порог: 8 вступлений за 20 секунд\n"
        "/badwords on|off — фильтр оскорблений\n"
        "/badword_action delete|warn|mute [10m|1h|1d] — действие фильтра\n"
        "/badword_add слово · /badword_del слово — список слов")

@router.message(Command("panel"))
async def panel(m:Message,db):
    if not await db.has_permission(m.from_user.id,"settings.manage") and not await db.is_owner(m.from_user.id):
        await m.answer("⛔ Нет доступа к панели.");return
    await m.answer("⚙️ <b>Панель FrostyVibe</b>\nВыберите раздел:",reply_markup=keyboard())

@router.callback_query(F.data.startswith("p:"))
async def panel_callback(q:CallbackQuery,db):
    if not await db.has_permission(q.from_user.id,"settings.manage") and not await db.is_owner(q.from_user.id):
        await q.answer("Нет доступа",show_alert=True);return
    key=q.data.split(":",1)[1]
    content={
        "mod":"<b>Модерация</b>\n/warn /warnings /unwarn /mute /unmute /ban /unban /kick",
        "roles":"<b>Роли</b>\n/roles · /setrole ID роль · /delrole ID",
        "log":"Журнал группы: /modlog",
        "flood":"Антифлуд: /antiflood on|off\nПорог: /floodlimit 6 8",
        "owner":f"Владелец: <code>{await db.get_owner()}</code>\n/transfer_owner TELEGRAM_ID",
        "help":"Команды: /help"
    }.get(key,"Раздел не найден.")
    await q.message.edit_text(content,reply_markup=keyboard())
    await q.answer()

@router.message(Command("antiflood"))
async def antiflood(m:Message,db):
    if m.chat.type=="private" or not await db.has_permission(m.from_user.id,"settings.manage"):
        await m.answer("⛔ Недостаточно прав или команда не в группе.");return
    value=(m.text or "").split()
    if len(value)!=2 or value[1].lower() not in ("on","off"):
        await m.answer("Использование: /antiflood on|off");return
    async with db.pool.acquire() as c:
        await c.execute("""INSERT INTO chat_settings(chat_id,antiflood_enabled) VALUES($1,$2)
            ON CONFLICT(chat_id) DO UPDATE SET antiflood_enabled=EXCLUDED.antiflood_enabled,
            updated_by=$3,updated_at=NOW()""",m.chat.id,value[1].lower()=="on",m.from_user.id)
    await db.log(m.from_user.id,"antiflood_changed",m.chat.id,None,{"enabled":value[1].lower()=="on"})
    await m.answer("Антифлуд "+("включён." if value[1].lower()=="on" else "выключен."))

@router.message(Command("floodlimit"))
async def floodlimit(m:Message,db):
    if m.chat.type=="private" or not await db.has_permission(m.from_user.id,"settings.manage"):
        await m.answer("⛔ Недостаточно прав или команда не в группе.");return
    p=(m.text or "").split()
    if len(p)!=3 or not all(x.isdigit() for x in p[1:]):
        await m.answer("Использование: /floodlimit 6 8 (сообщений за секунды)");return
    maximum,interval=map(int,p[1:])
    if not 3<=maximum<=30 or not 3<=interval<=60:
        await m.answer("Допустимо: 3–30 сообщений за 3–60 секунд.");return
    async with db.pool.acquire() as c:
        await c.execute("""INSERT INTO chat_settings(chat_id,max_messages,interval_seconds)
            VALUES($1,$2,$3) ON CONFLICT(chat_id) DO UPDATE SET max_messages=$2,
            interval_seconds=$3,updated_by=$4,updated_at=NOW()""",m.chat.id,maximum,interval,m.from_user.id)
    await m.answer(f"Порог антифлуда: {maximum} сообщений за {interval} секунд.")
