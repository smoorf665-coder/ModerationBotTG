import html
import re
from datetime import datetime, timedelta, timezone

from aiogram import Router, F, Bot
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ChatPermissions
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.dispatcher.event.bases import SkipHandler

router = Router()
WIZARDS = {}\nPANEL_MESSAGES = {}\n\nasync def clear_wizard(bot, key, chat_id):\n    state = WIZARDS.pop(key, None) or {}\n    for message_id in state.get('prompt_ids', []):\n        try:\n            await bot.delete_message(chat_id, message_id)\n        except (TelegramBadRequest, TelegramForbiddenError):\n            pass\n

def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=data) for label, data in row]
        for row in rows
    ])

def main_keyboard(can_mod=True, can_roles=True, can_settings=True, can_log=True, is_owner=False):
    rows = []
    if can_mod:
        rows.append([("🛡 МОДЕРАЦИЯ", "p:mod")])
    if can_roles:
        rows.append([("👥 УПРАВЛЕНИЕ РОЛЯМИ", "p:roles")])
    if can_settings:
        rows.append([("🛡 ЗАЩИТА ЧАТА", "p:protect"), ("⚙️ НАСТРОЙКИ", "p:settings")])
    if can_log:
        rows.append([("📋 ЖУРНАЛ", "p:log")])
    if is_owner:
        rows.append([("👑 ЦЕНТР ВЛАДЕЛЬЦА", "p:owner")])
    rows.append([("❔ ПОМОЩЬ", "p:help")])
    return kb(rows)


async def main_keyboard_for(db, user_id):
    return main_keyboard(
        can_mod=any([await db.has_permission(user_id, p) for p in ("warn", "mute", "ban", "kick", "unban", "moderation.manage")]),
        can_roles=await db.has_permission(user_id, "roles.manage"),
        can_settings=await db.has_permission(user_id, "settings.manage"),
        can_log=await db.has_permission(user_id, "moderation.manage"),
        is_owner=await db.is_owner(user_id),
    )

def back(section="home"):
    return kb([[("⬅️ Назад", "p:" + section), ("🏠 Главное меню", "p:home")]])

async def moderation_keyboard(db, user_id):
    rows = []
    actions = [
        ("warn", ("⚠️ ВЫДАТЬ ВАРН", "act:warn")),
        ("mute", ("🔇 ВЫДАТЬ МУТ", "act:mute")),
        ("ban", ("⛔ ЗАБАНИТЬ", "act:ban")),
        ("kick", ("👢 КИКНУТЬ", "act:kick")),
        ("mute", ("🔊 СНЯТЬ МУТ", "act:unmute")),
        ("unban", ("✅ РАЗБАНИТЬ", "act:unban")),
        ("warn", ("📑 ПРЕДУПРЕЖДЕНИЯ", "act:warnings")),
        ("moderation.manage", ("👤 ИНФОРМАЦИЯ", "act:userinfo")),
    ]
    visible = [button for permission, button in actions if await db.has_permission(user_id, permission)]
    for index in range(0, len(visible), 2):
        rows.append(visible[index:index + 2])
    if await db.has_permission(user_id, "moderation.manage"):
        rows.append([("📋 ЖУРНАЛ НАКАЗАНИЙ", "p:log")])
    rows.append([("↩️ НАЗАД", "p:home")])
    return kb(rows)

def protection_keyboard():
    return kb([
        [("🌊 АНТИФЛУД", "cfg:flood"), ("🚨 АНТИРЕЙД", "cfg:raid")],
        [("🤬 ФИЛЬТР СЛОВ", "cfg:words"), ("🖼 МЕДИА-ФИЛЬТР", "cfg:media")],
        [("↩️ НАЗАД", "p:home")],
    ])

async def can_open_panel(db, user_id):
    checks = ("settings.manage", "roles.manage", "moderation.manage", "warn", "mute", "ban", "kick", "unban")
    for permission in checks:
        if await db.has_permission(user_id, permission):
            return True
    return False

async def can_open_panel(db, user_id):
    checks = ('settings.manage', 'roles.manage', 'moderation.manage', 'warn', 'mute', 'ban', 'kick', 'unban')
    for permission in checks:
        if await db.has_permission(user_id, permission):
            return True
    return False

def settings_keyboard():
    return kb([
        [("🌊 АНТИФЛУД", "cfg:flood"), ("🚨 АНТИРЕЙД", "cfg:raid")],
        [("🤬 ФИЛЬТР СЛОВ", "cfg:words"), ("🖼 МЕДИА-ФИЛЬТР", "cfg:media")],
        [("↩️ НАЗАД", "p:home")],
    ])

@router.message(CommandStart())
async def start(m: Message, db):
    owner = await db.get_owner()
    await m.answer(
        "🛡 <b>lemochik · moderation</b>\n\n"
        "Бот запущен. Владелец: <code>" + str(owner) + "</code>.\n"
        "Команды: /help · Панель: /panel"
    )

@router.message(Command("help"))
async def help_cmd(m: Message):
    await m.answer(
        "<b>Модерация (ответом, @username или ID)</b>\n"
        "/warn @username причина · /warnings @username · /unwarn @username ID\n"
        "/mute @username 10m причина · /unmute @username\n"
        "/ban @username 1d причина · /unban @username · /kick @username причина\n"
        "/modlog · /userinfo @username\n\n"
        "<b>Управление</b>\n/roles · /setrole @username роль · /delrole @username\n"
        "/antiflood on|off · /floodlimit число интервал_сек\n"
        "/owner · /transfer_owner ID · /panel\n\n"
        "<b>Защита чата</b>\n/media photo|video|gif|sticker|voice|videonote|document|audio on|off\n"
        "/antiraid on|off · /badwords on|off\n"
        "/badword_action delete|warn|mute [10m|1h|1d]\n"
        "/badword_add слово · /badword_del слово"
    )

@router.message(Command("panel"))
async def panel(m: Message, db, bot: Bot):
    key = (m.from_user.id, m.chat.id)
    await clear_wizard(bot, key, m.chat.id)
    old_panel_id = PANEL_MESSAGES.pop(key, None)
    if old_panel_id:
        try:
            await bot.delete_message(m.chat.id, old_panel_id)
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
    if not await can_open_panel(db, m.from_user.id):
        await m.answer("⛔ Нет доступа к панели.")
        return
    sent = await m.answer("✦ <b>LEMOCHIK · CONTROL CENTER</b>\\n\\nВыберите раздел управления:", reply_markup=await main_keyboard_for(db, m.from_user.id))
    PANEL_MESSAGES[key] = sent.message_id

@router.callback_query(F.data.startswith("p:"))
async def panel_callback(q: CallbackQuery, db):
    if not await can_open_panel(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    key = q.data.split(":", 1)[1]
    if key == "roles" and not await db.has_permission(q.from_user.id, "roles.manage"):
        await q.answer("Нет доступа к управлению ролями", show_alert=True); return
    if key == "log" and not await db.has_permission(q.from_user.id, "moderation.manage"):
        await q.answer("Нет доступа к журналу", show_alert=True); return
    if key in ("settings", "protect") and not await db.has_permission(q.from_user.id, "settings.manage"):
        await q.answer("Нет доступа к настройкам", show_alert=True); return
    if key == "mod" and not any([await db.has_permission(q.from_user.id, p) for p in ("warn", "mute", "ban", "kick", "unban", "moderation.manage")]):
        await q.answer("Нет доступа к модерации", show_alert=True); return
    if key == "owner" and not await db.is_owner(q.from_user.id):
        await q.answer("Этот раздел доступен только владельцу.", show_alert=True)
        return
    if key == "home":
        text = "✦ <b>FROSTYVIBE · CONTROL CENTER</b>\n\nВыберите раздел управления:"
        markup = await main_keyboard_for(db, q.from_user.id)
    elif key == "mod":
        text, markup = "✦ <b>MODERATION CENTER</b>\n\nДоступные действия по твоим разрешениям:", await moderation_keyboard(db, q.from_user.id)
    elif key == "protect":
        text, markup = "🛡 <b>Защита чата</b>\nВыбери нужную настройку:", protection_keyboard()
    elif key == "settings":
        text, markup = "⚙️ <b>Настройки</b>\nВсе настройки сгруппированы по разделам:", settings_keyboard()
    elif key == "roles":
        text = "✦ <b>ROLE CENTER</b>\n\nСоздание ролей, назначение участникам и управление разрешениями."
        rows = [
            [("➕ ВЫДАТЬ РОЛЬ", "role:assign"), ("➖ СНЯТЬ РОЛЬ", "role:remove")],
            [("✨ СОЗДАТЬ РОЛЬ", "role:create")],
        ]
        if await db.is_owner(q.from_user.id):
            rows.append([("⚙️ КОНСТРУКТОР ПРАВ", "role:list:edit")])
        rows.extend([[("👥 УЧАСТНИКИ ПО РОЛЯМ", "role:list:users")], [("↩️ НАЗАД", "p:home")]])
        markup = kb(rows)
    elif key == "log":
        text, markup = "📋 <b>Журнал модерации</b>\nПоследние действия можно посмотреть командой /modlog.", back()
    elif key == "owner":
        text = f"👑 <b>Владелец</b>\nТекущий ID: <code>{await db.get_owner()}</code>\nПередача: /transfer_owner TELEGRAM_ID"
        markup = back()
    else:
        text, markup = "❔ <b>Помощь</b>\nВсе команды: /help", back()
    await q.message.edit_text(text, reply_markup=markup)
    await q.answer()

@router.callback_query(F.data.startswith("cfg:"))
async def config_menu(q: CallbackQuery, db):
    if not await db.has_permission(q.from_user.id, "settings.manage") and not await db.is_owner(q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    key = q.data.split(":", 1)[1]
    if key not in {"flood", "raid", "words", "media", "floodlimit"}:
        await q.answer("Неизвестный раздел.", show_alert=True)
        return
    chat_id = q.message.chat.id
    async with db.pool.acquire() as c:
        if key == "flood":
            row = await c.fetchrow("SELECT antiflood_enabled,max_messages,interval_seconds FROM chat_settings WHERE chat_id=$1", chat_id)
            enabled, limit, interval = (row["antiflood_enabled"], row["max_messages"], row["interval_seconds"]) if row else (True, 6, 8)
            text = f"🌊 <b>Антифлуд</b>\nСостояние: {'включён' if enabled else 'выключен'}\nПорог: {limit} сообщений за {interval} сек."
            markup = kb([[("🔴 Выключить" if enabled else "🟢 Включить", "toggle:flood")],
                          [("➖ Порог", "cfg:floodlimit")], [("⬅️ Назад", "p:protect")]])
        elif key == "raid":
            row = await c.fetchrow("SELECT enabled,join_threshold,interval_seconds FROM raid_settings WHERE chat_id=$1", chat_id)
            enabled, threshold, interval = (row["enabled"], row["join_threshold"], row["interval_seconds"]) if row else (False, 8, 20)
            text = f"🚨 <b>Антирейд</b>\nСостояние: {'включён' if enabled else 'выключен'}\nПорог: {threshold} вступлений за {interval} сек."
            markup = kb([[("🔴 Выключить" if enabled else "🟢 Включить", "toggle:raid")],
                          [("⬅️ Назад", "p:protect")]])
        elif key == "words":
            row = await c.fetchrow("SELECT badwords_enabled,badword_action,mute_seconds FROM content_guard_settings WHERE chat_id=$1", chat_id)
            enabled, action, seconds = (row["badwords_enabled"], row["badword_action"], row["mute_seconds"]) if row else (False, "delete", 600)
            text = f"🤬 <b>Фильтр слов</b>\nСостояние: {'включён' if enabled else 'выключен'}\nДействие: {action}\nСрок мута: {seconds // 60} мин.\nДобавить/удалить слова: /badword_add, /badword_del"
            markup = kb([[("🔴 Выключить" if enabled else "🟢 Включить", "toggle:words")],
                          [("🗑 Удалять", "wordaction:delete"), ("⚠️ Варн", "wordaction:warn"), ("🔇 Мут", "wordaction:mute")],
                          [("⬅️ Назад", "p:protect")]])
        elif key == "media":
            row = await c.fetchrow("SELECT media_rules FROM content_guard_settings WHERE chat_id=$1", chat_id)
            rules = dict(row["media_rules"] or {}) if row else {}
            labels = [("photo","Фото"),("video","Видео"),("gif","GIF"),("sticker","Стикеры"),("voice","Голосовые"),("videonote","Видео-кружки"),("document","Документы"),("audio","Аудио"),("contact","Контакты"),("location","Геолокация"),("venue","Места"),("poll","Опросы"),("dice","Кубики"),("game","Игры")]
            rows = [[(f"{'🚫' if rules.get(k) else '✅'} {label}", f"media:{k}")] for k,label in labels]
            rows.append([("⬅️ Назад","p:protect")])
            text = "🖼 <b>Ограничения медиа</b>\nНажми на тип, чтобы переключить запрет."
            markup = kb(rows)
        elif key == "floodlimit":
            WIZARDS[(q.from_user.id, chat_id)] = {"step":"floodlimit"}
            text, markup = "Отправь одним сообщением два числа: максимум сообщений и интервал в секундах. Например: <code>6 8</code>.", back("settings")
        else:
            text, markup = "Раздел не найден.", back()
    await q.message.edit_text(text, reply_markup=markup)
    await q.answer()

@router.callback_query(F.data.startswith("toggle:"))
async def toggle_config(q: CallbackQuery, db):
    if not await db.has_permission(q.from_user.id, "settings.manage") and not await db.is_owner(q.from_user.id):
        await q.answer("Нет доступа", show_alert=True); return
    key = q.data.split(":",1)[1]
    if key not in {"flood", "raid", "words"}:
        await q.answer("Неизвестная настройка.", show_alert=True)
        return
    chat_id = q.message.chat.id
    async with db.pool.acquire() as c:
        if key == "flood":
            row = await c.fetchrow("SELECT antiflood_enabled FROM chat_settings WHERE chat_id=$1", chat_id)
            enabled = not (row["antiflood_enabled"] if row else True)
            await c.execute("""INSERT INTO chat_settings(chat_id,antiflood_enabled) VALUES($1,$2)
                ON CONFLICT(chat_id) DO UPDATE SET antiflood_enabled=$2,updated_by=$3,updated_at=NOW()""", chat_id, enabled, q.from_user.id)
            next_key = "flood"
        elif key == "raid":
            row = await c.fetchrow("SELECT enabled FROM raid_settings WHERE chat_id=$1", chat_id)
            enabled = not (row["enabled"] if row else False)
            await c.execute("""INSERT INTO raid_settings(chat_id,enabled) VALUES($1,$2)
                ON CONFLICT(chat_id) DO UPDATE SET enabled=$2,updated_by=$3,updated_at=NOW()""", chat_id, enabled, q.from_user.id)
            next_key = "raid"
        else:
            row = await c.fetchrow("SELECT badwords_enabled FROM content_guard_settings WHERE chat_id=$1", chat_id)
            enabled = not (row["badwords_enabled"] if row else False)
            await c.execute("""INSERT INTO content_guard_settings(chat_id,badwords_enabled) VALUES($1,$2)
                ON CONFLICT(chat_id) DO UPDATE SET badwords_enabled=$2,updated_by=$3,updated_at=NOW()""", chat_id, enabled, q.from_user.id)
            next_key = "words"
    await q.answer("Настройка обновлена")
    await config_menu_refresh(q, db, next_key)

async def config_menu_refresh(q, db, key):
    # Reuse the same callback rendering path without relying on synthetic callback updates.
    if key == "flood":
        async with db.pool.acquire() as c:
            row = await c.fetchrow("SELECT antiflood_enabled,max_messages,interval_seconds FROM chat_settings WHERE chat_id=$1", q.message.chat.id)
        enabled, limit, interval = (row["antiflood_enabled"],row["max_messages"],row["interval_seconds"]) if row else (True,6,8)
        text=f"🌊 <b>Антифлуд</b>\nСостояние: {'включён' if enabled else 'выключен'}\nПорог: {limit} сообщений за {interval} сек."
        markup=kb([[("🔴 Выключить" if enabled else "🟢 Включить","toggle:flood")],[("➖ Порог","cfg:floodlimit")],[("⬅️ Назад","p:protect")]])
    elif key == "raid":
        async with db.pool.acquire() as c:
            row = await c.fetchrow("SELECT enabled,join_threshold,interval_seconds FROM raid_settings WHERE chat_id=$1", q.message.chat.id)
        enabled, threshold, interval = (row["enabled"],row["join_threshold"],row["interval_seconds"]) if row else (False,8,20)
        text=f"🚨 <b>Антирейд</b>\nСостояние: {'включён' if enabled else 'выключен'}\nПорог: {threshold} вступлений за {interval} сек."
        markup=kb([[("🔴 Выключить" if enabled else "🟢 Включить","toggle:raid")],[("⬅️ Назад","p:protect")]])
    else:
        async with db.pool.acquire() as c:
            row = await c.fetchrow("SELECT badwords_enabled,badword_action,mute_seconds FROM content_guard_settings WHERE chat_id=$1", q.message.chat.id)
        enabled, action, seconds = (row["badwords_enabled"],row["badword_action"],row["mute_seconds"]) if row else (False,"delete",600)
        text=f"🤬 <b>Фильтр слов</b>\nСостояние: {'включён' if enabled else 'выключен'}\nДействие: {action}\nСрок мута: {seconds//60} мин.\nДобавить/удалить слова: /badword_add, /badword_del"
        markup=kb([[("🔴 Выключить" if enabled else "🟢 Включить","toggle:words")],[("🗑 Удалять","wordaction:delete"),("⚠️ Варн","wordaction:warn"),("🔇 Мут","wordaction:mute")],[("⬅️ Назад","p:protect")]])
    await q.message.edit_text(text, reply_markup=markup)

@router.callback_query(F.data.startswith("wordaction:"))
async def word_action(q: CallbackQuery, db):
    if not await db.has_permission(q.from_user.id,"settings.manage") and not await db.is_owner(q.from_user.id):
        await q.answer("Нет доступа",show_alert=True); return
    action=q.data.split(":",1)[1]
    if action not in {"delete", "warn", "mute"}:
        await q.answer("Неизвестное действие.", show_alert=True)
        return
    async with db.pool.acquire() as c:
        await c.execute("""INSERT INTO content_guard_settings(chat_id,badword_action) VALUES($1,$2)
            ON CONFLICT(chat_id) DO UPDATE SET badword_action=$2,updated_by=$3,updated_at=NOW()""",
            q.message.chat.id,action,q.from_user.id)
    await q.answer("Действие фильтра изменено")
    await config_menu_refresh(q,db,"words")

@router.callback_query(F.data.startswith("media:"))
async def media_toggle(q: CallbackQuery, db):
    if not await db.has_permission(q.from_user.id,"settings.manage") and not await db.is_owner(q.from_user.id):
        await q.answer("Нет доступа",show_alert=True); return
    key=q.data.split(":",1)[1]
    if key not in {"photo","video","gif","sticker","voice","videonote","document","audio","contact","location","venue","poll","dice","game"}:
        await q.answer("Неизвестный тип медиа.", show_alert=True)
        return
    async with db.pool.acquire() as c:
        row=await c.fetchrow("SELECT media_rules FROM content_guard_settings WHERE chat_id=$1",q.message.chat.id)
        rules=dict(row["media_rules"] or {}) if row else {}
        enabled=not rules.get(key,False)
        await c.execute("""INSERT INTO content_guard_settings(chat_id,media_rules) VALUES($1,jsonb_build_object($2,$3))
            ON CONFLICT(chat_id) DO UPDATE SET media_rules=jsonb_set(content_guard_settings.media_rules,ARRAY[$2],to_jsonb($3::boolean),TRUE),
            updated_by=$4,updated_at=NOW()""",q.message.chat.id,key,enabled,q.from_user.id)
    await q.answer("Ограничение включено" if enabled else "Ограничение выключено")
    await config_menu(q,db) if False else None
    # Refresh the media submenu.
    async with db.pool.acquire() as c:
        row=await c.fetchrow("SELECT media_rules FROM content_guard_settings WHERE chat_id=$1",q.message.chat.id)
    rules=dict(row["media_rules"] or {})
    labels=[("photo","Фото"),("video","Видео"),("gif","GIF"),("sticker","Стикеры"),("voice","Голосовые"),("videonote","Видео-кружки"),("document","Документы"),("audio","Аудио"),("contact","Контакты"),("location","Геолокация"),("venue","Места"),("poll","Опросы"),("dice","Кубики"),("game","Игры")]
    rows=[[(f"{'🚫' if rules.get(k) else '✅'} {label}",f"media:{k}")] for k,label in labels]
    rows.append([("⬅️ Назад","p:protect")])
    await q.message.edit_reply_markup(reply_markup=kb(rows))

@router.callback_query(F.data.startswith("act:"))
async def moderation_action(q: CallbackQuery, db):
    action=q.data.split(":",1)[1]
    permissions={"warn":"warn","mute":"mute","ban":"ban","kick":"kick","unmute":"mute","unban":"unban","warnings":"warn","userinfo":"moderation.manage"}
    if action not in permissions:
        await q.answer("Неизвестное действие.", show_alert=True)
        return
    if not await db.has_permission(q.from_user.id,permissions[action]):
        await q.answer("Недостаточно прав",show_alert=True); return
    wizard_key = (q.from_user.id, q.message.chat.id)
    await clear_wizard(q.bot, wizard_key, q.message.chat.id)
    WIZARDS[wizard_key]={"step":"target","action":action,"prompt_ids":[]}
    PANEL_MESSAGES[wizard_key] = q.message.message_id
    await q.message.edit_text(
        f"Выбрано действие: <b>{html.escape(action)}</b>\n"
        "Теперь отправь @username или Telegram ID пользователя. Можно также ответить на его сообщение.",
        reply_markup=back("mod"))
    await q.answer()

@router.callback_query(F.data.startswith("dur:"))
async def choose_duration(q: CallbackQuery):
    state=WIZARDS.get((q.from_user.id,q.message.chat.id))
    if not state or state.get("step")!="duration":
        await q.answer("Начни действие заново.",show_alert=True); return
    value=q.data.split(":",1)[1]
    if value=="custom":
        state["step"]="custom_duration"
        await q.message.edit_text("Отправь свой срок, например <code>45m</code>, <code>2h</code> или <code>3d</code>.")
    else:
        if not value.isdigit() or not 60 <= int(value) <= 366 * 86400:
            await q.answer("Недопустимый срок.", show_alert=True)
            return
        state["duration"]=int(value)
        state["step"]="reason"
        await q.message.edit_text("Напиши причину наказания одним сообщением или нажми «Без причины».",
            reply_markup=kb([[("Без причины","reason:none")],[("❌ Отмена","wiz:cancel")]]))
    await q.answer()

@router.callback_query(F.data.startswith("reason:"))
async def no_reason(q: CallbackQuery):
    state=WIZARDS.get((q.from_user.id,q.message.chat.id))
    if not state:return
    if q.data != "reason:none":
        await q.answer("Неизвестная кнопка.", show_alert=True)
        return
    state["reason"]="Причина не указана"
    state["step"]="confirm"
    await q.message.edit_text("Подтверди действие:",reply_markup=kb([[("✅ Подтвердить","wiz:apply"),("❌ Отмена","wiz:cancel")]]))
    await q.answer()

@router.callback_query(F.data.startswith("wiz:"))
async def wizard_buttons(q: CallbackQuery, db, bot: Bot):
    key=(q.from_user.id,q.message.chat.id)
    state=WIZARDS.get(key)
    if q.data=="wiz:cancel":
        WIZARDS.pop(key,None)
        await q.message.edit_text("Действие отменено.",reply_markup=back("mod"))
        await q.answer(); return
    if q.data != "wiz:apply":
        await q.answer("Неизвестная кнопка.", show_alert=True); return
    if not state or state.get("step")!="confirm":
        await q.answer("Сценарий устарел.",show_alert=True); return
    action=state["action"]
    permission_map={"warn":"warn","mute":"mute","ban":"ban","kick":"kick","unmute":"mute","unban":"unban","warnings":"warn","userinfo":"moderation.manage"}
    if action not in permission_map or not await db.has_permission(q.from_user.id, permission_map[action]):
        WIZARDS.pop(key,None)
        await q.answer("Твои права изменились. Начни заново.", show_alert=True)
        return
    target=state["target"]; reason=state.get("reason","Причина не указана")
    try:
        if action in ("mute","ban","kick") and await is_admin(bot,q.message.chat.id,target["id"]):
            await q.answer("Нельзя применить это действие к администратору.",show_alert=True); return
        if action=="warn":
            async with db.pool.acquire() as c:
                await c.execute("INSERT INTO punishments(chat_id,user_id,kind,reason,moderator_id) VALUES($1,$2,'warn',$3,$4)",
                    q.message.chat.id,target["id"],reason,q.from_user.id)
        elif action=="mute":
            until=datetime.now(timezone.utc)+timedelta(seconds=state["duration"])
            try:
                member=await bot.get_chat_member(q.message.chat.id,target["id"])
                absent=member.status in (ChatMemberStatus.LEFT,ChatMemberStatus.KICKED)
            except (TelegramBadRequest,TelegramForbiddenError):
                absent=True
            if absent:
                async with db.pool.acquire() as c:
                    await c.execute(
                        """INSERT INTO pending_mutes(chat_id,user_id,reason,moderator_id,expires_at)
                           VALUES($1,$2,$3,$4,$5)
                           ON CONFLICT(chat_id,user_id) DO UPDATE SET reason=EXCLUDED.reason,
                             moderator_id=EXCLUDED.moderator_id,expires_at=EXCLUDED.expires_at,created_at=NOW()""",
                        q.message.chat.id,target["id"],reason,q.from_user.id,until
                    )
                await db.log(q.from_user.id,"mute_queued",q.message.chat.id,target["id"],{"reason":reason,"expires_at":until.isoformat()})
            else:
                await bot.restrict_chat_member(q.message.chat.id,target["id"],ChatPermissions(can_send_messages=False),until_date=until)
                await save_punishment(db,q,target["id"],"mute",reason,until)
        elif action=="ban":
            until=datetime.now(timezone.utc)+timedelta(seconds=state["duration"])
            await bot.ban_chat_member(q.message.chat.id,target["id"],until_date=until)
            await save_punishment(db,q,target["id"],"ban",reason,until)
        elif action=="kick":
            await bot.ban_chat_member(q.message.chat.id,target["id"])
            await bot.unban_chat_member(q.message.chat.id,target["id"],only_if_banned=True)
            await save_punishment(db,q,target["id"],"kick",reason,None)
        elif action=="unmute":
            chat=await bot.get_chat(q.message.chat.id)
            await bot.restrict_chat_member(q.message.chat.id,target["id"],chat.permissions or ChatPermissions(can_send_messages=True))
            async with db.pool.acquire() as c:
                await c.execute("DELETE FROM pending_mutes WHERE chat_id=$1 AND user_id=$2",q.message.chat.id,target["id"])
            await deactivate(db,q.message.chat.id,target["id"],"mute")
        elif action=="unban":
            await bot.unban_chat_member(q.message.chat.id,target["id"],only_if_banned=True)
            await deactivate(db,q.message.chat.id,target["id"],"ban")
        elif action in ("warnings","userinfo"):
            WIZARDS.pop(key,None)
            await q.message.edit_text(f"Для подробного просмотра используй /{action} {target['id']}.",reply_markup=back("mod"))
            await q.answer(); return
        await db.log(q.from_user.id,action,q.message.chat.id,target["id"],{"reason":reason})
        WIZARDS.pop(key,None)
        await q.message.edit_text(f"✅ Действие <b>{html.escape(action)}</b> выполнено для <a href=\"tg://user?id={target['id']}\">{html.escape(target['name'])}</a>.",reply_markup=back("mod"))
    except (TelegramBadRequest,TelegramForbiddenError) as e:
        await q.message.edit_text("Не получилось выполнить действие: "+html.escape(str(e)),reply_markup=back("mod"))
    await q.answer()

async def is_admin(bot,chat_id,user_id):
    try:
        member=await bot.get_chat_member(chat_id,user_id)
    except (TelegramBadRequest,TelegramForbiddenError):
        return False
    return member.status in (ChatMemberStatus.CREATOR,ChatMemberStatus.ADMINISTRATOR)

async def save_punishment(db,q,user_id,kind,reason,until):
    async with db.pool.acquire() as c:
        await c.execute("INSERT INTO punishments(chat_id,user_id,kind,reason,moderator_id,expires_at) VALUES($1,$2,$3,$4,$5,$6)",
            q.message.chat.id,user_id,kind,reason,q.from_user.id,until)

async def deactivate(db,chat_id,user_id,kind):
    async with db.pool.acquire() as c:
        await c.execute("UPDATE punishments SET active=FALSE WHERE chat_id=$1 AND user_id=$2 AND kind=$3 AND active=TRUE",chat_id,user_id,kind)

async def wizard_answer(m, state, text, **kwargs):
    message = await m.answer(text, **kwargs)
    state.setdefault("prompt_ids", []).append(message.message_id)
    return message

@router.message(F.text & ~F.text.startswith("/"))
async def wizard_input(m: Message, db):
    key=(m.from_user.id,m.chat.id)
    state=WIZARDS.get(key)
    if not state:
        raise SkipHandler
    state.setdefault("prompt_ids", [])\n    step=state.get("step")
    if step=="target":
        raw=(m.text or "").strip()
        if m.reply_to_message and m.reply_to_message.from_user:
            user=m.reply_to_message.from_user
            target={"id":user.id,"name":user.full_name}
        elif re.fullmatch(r"\d{5,20}",raw):
            user_id=int(raw)
            async with db.pool.acquire() as c:
                row=await c.fetchrow("SELECT full_name FROM chat_users WHERE chat_id=$1 AND user_id=$2",m.chat.id,user_id)
            target={"id":user_id,"name":row["full_name"] if row else str(user_id)}
        elif re.fullmatch(r"@[A-Za-z0-9_]{5,32}",raw):
            async with db.pool.acquire() as c:
                row=await c.fetchrow("SELECT user_id,full_name FROM chat_users WHERE chat_id=$1 AND lower(username)=$2",m.chat.id,raw[1:].lower())
            if not row:
                await wizard_answer(m, state, "Не нашёл этот @username среди уже замеченных участников. Попроси его написать в группе."); return
            target={"id":row["user_id"],"name":row["full_name"]}
        else:
            await m.answer("Отправь @username, числовой ID или ответь на сообщение."); return
        if target["id"]==m.from_user.id:
            await m.answer("Нельзя применить действие к самому себе."); return
        state["target"]=target
        if state["action"] in ("mute","ban"):
            state["step"]="duration"
            await m.answer("Выбери срок:",reply_markup=kb([
                [("10 минут","dur:600"),("20 минут","dur:1200"),("30 минут","dur:1800")],
                [("1 час","dur:3600"),("1 день","dur:86400"),("Свой срок","dur:custom")],
                [("❌ Отмена","wiz:cancel")]]))
        else:
            state["step"]="reason"
            await m.answer("Напиши причину наказания или нажми «Без причины».",
                reply_markup=kb([[("Без причины","reason:none")],[("❌ Отмена","wiz:cancel")]]))
    elif step=="custom_duration":
        match=re.fullmatch(r"(\d+)(m|min|h|d)",(m.text or "").strip().lower())
        if not match:
            await m.answer("Формат: 45m, 2h или 3d."); return
        amount=int(match.group(1)); unit=match.group(2)
        seconds=amount*({"m":60,"min":60,"h":3600,"d":86400}[unit])
        if not 60<=seconds<=366*86400:
            await m.answer("Срок должен быть от 1 минуты до 366 дней."); return
        state["duration"]=seconds; state["step"]="reason"
        await m.answer("Напиши причину наказания или нажми «Без причины».",
            reply_markup=kb([[("Без причины","reason:none")],[("❌ Отмена","wiz:cancel")]]))
    elif step=="reason":
        state["reason"]=(m.text or "").strip()[:500] or "Причина не указана"
        state["step"]="confirm"
        await m.answer("Проверь действие и подтверди его:",reply_markup=kb([
            [("✅ Подтвердить","wiz:apply"),("❌ Отмена","wiz:cancel")]]))
    elif step=="floodlimit":
        if not await db.has_permission(m.from_user.id, "settings.manage"):
            WIZARDS.pop(key,None)
            await m.answer("⛔ Настройка доступна только управляющим.")
            return
        parts=(m.text or "").split()
        if len(parts)!=2 or not all(x.isdigit() for x in parts):
            await m.answer("Нужно два числа, например: 6 8."); return
        maximum,interval=map(int,parts)
        if not 3<=maximum<=30 or not 3<=interval<=60:
            await m.answer("Допустимо: 3–30 сообщений за 3–60 секунд."); return
        async with db.pool.acquire() as c:
            await c.execute("""INSERT INTO chat_settings(chat_id,max_messages,interval_seconds) VALUES($1,$2,$3)
                ON CONFLICT(chat_id) DO UPDATE SET max_messages=$2,interval_seconds=$3,updated_by=$4,updated_at=NOW()""",
                m.chat.id,maximum,interval,m.from_user.id)
        WIZARDS.pop(key,None)
        await m.answer(f"Порог антифлуда установлен: {maximum} сообщений за {interval} секунд.",reply_markup=kb([[("⬅️ В настройки","p:settings")]]))

@router.message(Command("antiflood"))
async def antiflood(m: Message, db):
    if m.chat.type=="private" or not await db.has_permission(m.from_user.id,"settings.manage"):
        await m.answer("⛔ Недостаточно прав или команда не в группе."); return
    value=(m.text or "").split()
    if len(value)!=2 or value[1].lower() not in ("on","off"):
        await m.answer("Использование: /antiflood on|off"); return
    async with db.pool.acquire() as c:
        await c.execute("""INSERT INTO chat_settings(chat_id,antiflood_enabled) VALUES($1,$2)
            ON CONFLICT(chat_id) DO UPDATE SET antiflood_enabled=EXCLUDED.antiflood_enabled,updated_by=$3,updated_at=NOW()""",
            m.chat.id,value[1].lower()=="on",m.from_user.id)
    await db.log(m.from_user.id,"antiflood_changed",m.chat.id,None,{"enabled":value[1].lower()=="on"})
    await m.answer("Антифлуд "+("включён." if value[1].lower()=="on" else "выключен."))

@router.message(Command("floodlimit"))
async def floodlimit(m: Message, db):
    if m.chat.type=="private" or not await db.has_permission(m.from_user.id,"settings.manage"):
        await m.answer("⛔ Недостаточно прав или команда не в группе."); return
    p=(m.text or "").split()
    if len(p)!=3 or not all(x.isdigit() for x in p[1:]):
        await m.answer("Использование: /floodlimit 6 8 (сообщений за секунды)"); return
    maximum,interval=map(int,p[1:])
    if not 3<=maximum<=30 or not 3<=interval<=60:
        await m.answer("Допустимо: 3–30 сообщений за 3–60 секунд."); return
    async with db.pool.acquire() as c:
        await c.execute("""INSERT INTO chat_settings(chat_id,max_messages,interval_seconds) VALUES($1,$2,$3)
            ON CONFLICT(chat_id) DO UPDATE SET max_messages=$2,interval_seconds=$3,updated_by=$4,updated_at=NOW()""",
            m.chat.id,maximum,interval,m.from_user.id)
    await m.answer(f"Порог антифлуда: {maximum} сообщений за {interval} секунд.")
