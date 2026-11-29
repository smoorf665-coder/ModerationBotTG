import html
import json
import re

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery

router = Router()

# These are bot permissions, not Telegram group-admin permissions.
PERMISSIONS = {
    "warn": "Выдавать предупреждения",
    "mute": "Выдавать мут",
    "ban": "Выдавать бан",
    "unban": "Снимать бан",
    "kick": "Кикать участников",
    "moderation.manage": "Открывать расширенную модерацию",
    "roles.manage": "Управлять ролями",
    "settings.manage": "Менять настройки защиты",
}
PROTECTED_PERMISSIONS = {"roles.manage", "settings.manage"}
ROLE_STATES = {}


def json_object(value):
    """Normalize asyncpg JSONB values (str) and already-decoded objects."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def kb(rows):
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=data) for label, data in row]
        for row in rows
    ])


def role_menu_keyboard(is_owner=False):
    rows = [
        [("➕ Выдать роль", "role:assign"), ("➖ Снять роль", "role:remove")],
        [("✨ Создать новую роль", "role:create")],
    ]
    if is_owner:
        rows.append([("⚙️ Конструктор прав ролей", "role:list:edit")])
    rows.extend([
        [("👥 Участники по ролям", "role:list:users")],
        [("↩️ В главное меню", "p:home")],
    ])
    return kb(rows)


async def allowed(db, user_id):
    return await db.is_owner(user_id) or await db.has_permission(user_id, "roles.manage")


async def show_roles(q, db, mode="edit"):
    async with db.pool.acquire() as c:
        rows = await c.fetch("SELECT id,name,is_system,permissions FROM roles WHERE name <> 'owner' ORDER BY is_system DESC,name")
    if not rows:
        await q.message.edit_text("Пока нет доступных ролей.", reply_markup=role_menu_keyboard(await db.is_owner(q.from_user.id)))
        return
    buttons = []
    for row in rows[:40]:
        active = sum(1 for value in json_object(row["permissions"]).values() if value)
        label = ("🛠" if row["is_system"] else "✦") + f" {row['name']} · {active} прав"
        action = "role:edit:" if mode == "edit" else "role:users:"
        buttons.append([(label, action + str(row["id"]))])
    buttons.append([("↩️ Назад к ролям", "role:home")])
    title = ("⚙️ <b>КОНСТРУКТОР ПРАВ</b>\\nВыбери роль, чтобы настроить доступы."
             if mode == "edit" else "👥 <b>СОСТАВ РОЛЕЙ</b>\\nВыбери роль, чтобы увидеть участников.")
    await q.message.edit_text(title, reply_markup=kb(buttons))


async def role_target(m: Message, db, raw: str | None):
    replied = m.reply_to_message.from_user if m.reply_to_message and m.reply_to_message.from_user else None
    if replied and not raw:
        return replied.id, replied.full_name
    if not raw:
        await m.answer("Отправь @username или Telegram ID. Можно также ответить на сообщение пользователя.")
        return None, None
    if raw.isdigit():
        user_id = int(raw)
        async with db.pool.acquire() as c:
            row = await c.fetchrow(
                "SELECT full_name FROM chat_users WHERE chat_id=$1 AND user_id=$2",
                m.chat.id, user_id
            )
        return user_id, row["full_name"] if row else str(user_id)
    if re.fullmatch(r"@[A-Za-z0-9_]{5,32}", raw):
        async with db.pool.acquire() as c:
            row = await c.fetchrow(
                "SELECT user_id,full_name FROM chat_users WHERE chat_id=$1 AND lower(username)=$2",
                m.chat.id, raw[1:].lower()
            )
        if row:
            return row["user_id"], row["full_name"]
        await m.answer("Бот пока не знает этот @username. Даже если человек состоит в группе, Telegram не даёт боту искать всех участников по нику. Попроси его написать в группе или ответь на его сообщение.")
        return None, None
    await m.answer("Нужен @username или числовой Telegram ID.")
    return None, None


@router.message(Command("roles"))
async def list_roles(m: Message, db):
    if not await allowed(db, m.from_user.id):
        await m.answer("⛔ Недостаточно прав.")
        return
    async with db.pool.acquire() as c:
        rows = await c.fetch("SELECT name,permissions,is_system FROM roles ORDER BY is_system DESC,name")
    lines = []
    for row in rows:
        active = [PERMISSIONS.get(k, k) for k, v in json_object(row["permissions"]).items() if v and k in PERMISSIONS]
        lines.append(f"• <b>{html.escape(row['name'])}</b> — {', '.join(active) if active else 'без прав'}")
    await m.answer("👥 <b>РОЛИ СЕРВЕРА</b>\n\n" + "\n".join(lines), reply_markup=role_menu_keyboard(await db.is_owner(m.from_user.id)))


@router.callback_query(F.data == "role:home")
async def role_home(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    await q.message.edit_text("✦ <b>FROSTYVIBE · ROLE CENTER</b>\n\nВыбери действие:", reply_markup=role_menu_keyboard(await db.is_owner(q.from_user.id)))
    await q.answer()


@router.callback_query(F.data == "role:create")
async def role_create_start(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    ROLE_STATES[(q.from_user.id, q.message.chat.id)] = {"step": "create"}
    await q.message.edit_text(
        "➕ <b>Создание роли</b>\nОтправь название роли одним сообщением. Можно использовать русские и английские буквы, цифры, дефис и _. От 2 до 24 символов.",
        reply_markup=kb([[("❌ Отмена", "role:cancel")]])
    )
    await q.answer()


@router.callback_query(F.data == "role:assign")
async def role_assign_start(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    ROLE_STATES[(q.from_user.id, q.message.chat.id)] = {"step": "assign_target"}
    await q.message.edit_text(
        "➕ <b>Выдача роли</b>\nОтправь @username или Telegram ID участника. Также можно ответить на его сообщение.",
        reply_markup=kb([[("❌ Отмена", "role:cancel")]])
    )
    await q.answer()


@router.callback_query(F.data.startswith("role:list:"))
async def role_list(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    mode = q.data.rsplit(":", 1)[1]
    if mode not in {"users", "edit"}:
        await q.answer("Неизвестный раздел.", show_alert=True)
        return
    if mode == "edit" and not await db.is_owner(q.from_user.id):
        await q.answer("Конструктор прав доступен только владельцу.", show_alert=True)
        return
    await show_roles(q, db, mode)
    await q.answer()


async def render_role_editor(q: CallbackQuery, db, role_id: int):
    async with db.pool.acquire() as c:
        role = await c.fetchrow("SELECT id,name,permissions,is_system FROM roles WHERE id=$1", role_id)
    if not role or role["name"] == "owner":
        await q.answer("Эту роль нельзя редактировать.", show_alert=True)
        return
    permissions = json_object(role["permissions"])
    rows = []
    for key, label in PERMISSIONS.items():
        enabled = bool(permissions.get(key))
        caption = ("✅ " if enabled else "⬜ ") + label
        rows.append([(caption, f"role:perm:{role_id}:{key}")])
    if not role["is_system"]:
        rows.append([("🗑 Удалить роль", f"role:delete:{role_id}")])
    rows.append([("⬅️ К списку ролей", "role:list:edit")])
    await q.message.edit_text(
        f"✦ <b>ROLE BUILDER</b>\n<b>{html.escape(role['name'])}</b>\n\n"
        f"Активных разрешений: <b>{sum(1 for value in permissions.values() if value)}</b>\n"
        "Нажимай на переключатели ниже. Изменения сохраняются сразу.",
        reply_markup=kb(rows)
    )


@router.callback_query(F.data.startswith("role:edit:"))
async def role_edit(q: CallbackQuery, db):
    if not await db.is_owner(q.from_user.id):
        await q.answer("Настраивать права ролей может только владелец.", show_alert=True)
        return
    role_id = int(q.data.rsplit(":", 1)[1])
    await render_role_editor(q, db, role_id)
    await q.answer()

@router.callback_query(F.data.startswith("role:perm:"))
async def role_permission_toggle(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    parts = q.data.split(":")
    if len(parts) != 4:
        await q.answer("Некорректная кнопка.", show_alert=True)
        return
    role_id, permission = int(parts[2]), parts[3]
    if permission not in PERMISSIONS:
        await q.answer("Неизвестное разрешение.", show_alert=True)
        return
    if not await db.is_owner(q.from_user.id):
        await q.answer("Изменять права ролей может только владелец.", show_alert=True)
        return
    async with db.pool.acquire() as c:
        role = await c.fetchrow("SELECT name,permissions FROM roles WHERE id=$1", role_id)
        if not role or role["name"] == "owner":
            await q.answer("Роль не найдена или защищена.", show_alert=True)
            return
        permissions = json_object(role["permissions"])
        permissions[permission] = not bool(permissions.get(permission))
        await c.execute("UPDATE roles SET permissions=$2::jsonb WHERE id=$1",
                        role_id, __import__("json").dumps(permissions, ensure_ascii=False))
    await q.answer("Право включено" if permissions[permission] else "Право выключено")
    await render_role_editor(q, db, role_id)


@router.callback_query(F.data.startswith("role:delete:"))
async def role_delete(q: CallbackQuery, db):
    if not await db.is_owner(q.from_user.id):
        await q.answer("Удалять роли может только владелец.", show_alert=True)
        return
    role_id = int(q.data.rsplit(":", 1)[1])
    async with db.pool.acquire() as c:
        role = await c.fetchrow("SELECT name,is_system FROM roles WHERE id=$1", role_id)
        if not role or role["is_system"] or role["name"] == "owner":
            await q.answer("Системную роль удалить нельзя.", show_alert=True)
            return
        assigned = await c.fetchval("SELECT COUNT(*) FROM user_roles WHERE role_id=$1", role_id)
        if assigned:
            await q.answer(f"Сначала сними эту роль со всех пользователей ({assigned}).", show_alert=True)
            return
        await c.execute("DELETE FROM roles WHERE id=$1", role_id)
    await q.answer("Роль удалена")
    await show_roles(q, db, "edit")


@router.callback_query(F.data.startswith("role:users:"))
async def role_users(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    role_id = int(q.data.rsplit(":", 1)[1])
    async with db.pool.acquire() as c:
        role = await c.fetchrow("SELECT name FROM roles WHERE id=$1", role_id)
        users = await c.fetch(
            """SELECT ur.telegram_id,
                      COALESCE(cu.full_name, ur.telegram_id::text) AS full_name,
                      cu.username
               FROM user_roles ur
               LEFT JOIN chat_users cu ON cu.user_id=ur.telegram_id AND cu.chat_id=$2
               WHERE ur.role_id=$1
               ORDER BY ur.assigned_at DESC LIMIT 100""",
            role_id, q.message.chat.id
        )
    if not role:
        await q.answer("Роль не найдена.", show_alert=True)
        return
    lines = [
        f"• <a href=\"tg://user?id={r['telegram_id']}\">{html.escape(r['full_name'])}</a>"
        + (f" · @{html.escape(r['username'])}" if r["username"] else "")
        for r in users
    ]
    await q.message.edit_text(
        f"👤 <b>Участники с ролью {html.escape(role['name'])}</b>\n"
        f"Назначено: <b>{len(users)}</b>\n\n"
        + ("\n".join(lines) if lines else "Пока никому не выдана."),
        reply_markup=kb([[("⬅️ К списку ролей", "role:list:users")]])
    )
    await q.answer()


@router.callback_query(F.data.startswith("role:select:"))
async def role_assign_select(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    state = ROLE_STATES.get((q.from_user.id, q.message.chat.id))
    if not state or state.get("step") != "choose_role":
        await q.answer("Начни выдачу роли заново.", show_alert=True)
        return
    role_id = int(q.data.rsplit(":", 1)[1])
    target = state["target"]
    owner_id = await db.get_owner()
    if target["id"] == owner_id:
        await q.answer("Нельзя менять роль владельца.", show_alert=True)
        return
    async with db.pool.acquire() as c:
        role = await c.fetchrow("SELECT id,name,permissions FROM roles WHERE id=$1 AND name <> 'owner'", role_id)
        if not role:
            await q.answer("Роль не найдена.", show_alert=True)
            return
        role_permissions = {k for k, v in json_object(role["permissions"]).items() if v and k in PERMISSIONS}
        actor_permissions = set((await db.permissions(q.from_user.id)).keys())
        if not await db.is_owner(q.from_user.id) and not role_permissions.issubset(actor_permissions):
            await q.answer("Нельзя выдать роль с правами выше твоих.", show_alert=True)
            return
        await c.execute(
            """INSERT INTO user_roles(telegram_id,role_id,assigned_by)
               VALUES($1,$2,$3)
               ON CONFLICT(telegram_id,role_id) DO UPDATE SET
               assigned_by=EXCLUDED.assigned_by,assigned_at=NOW()""",
            target["id"], role_id, q.from_user.id
        )
    await db.log(q.from_user.id, "role_assigned", q.message.chat.id, target["id"], {"role": role["name"]})
    ROLE_STATES.pop((q.from_user.id, q.message.chat.id), None)
    await q.message.edit_text(
        f"✦ <b>РОЛЬ НАЗНАЧЕНА</b>\nРоль: <b>{html.escape(role['name'])}</b>\nПользователь: "
        f"<a href=\"tg://user?id={target['id']}\">{html.escape(target['name'])}</a>.",
        reply_markup=role_menu_keyboard(await db.is_owner(q.from_user.id))
    )
    await q.answer("Роль назначена")


@router.callback_query(F.data == "role:remove")
async def role_remove_start(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    ROLE_STATES[(q.from_user.id, q.message.chat.id)] = {"step": "remove_target"}
    await q.message.edit_text("Отправь @username или ID участника, у которого нужно снять роль.", reply_markup=kb([[("❌ Отмена", "role:cancel")]]))
    await q.answer()


@router.callback_query(F.data == "role:cancel")
async def role_cancel(q: CallbackQuery, db):
    if not await allowed(db, q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return
    ROLE_STATES.pop((q.from_user.id, q.message.chat.id), None)
    await q.message.edit_text("Действие отменено.", reply_markup=role_menu_keyboard(await db.is_owner(q.from_user.id)))
    await q.answer()


@router.message(F.text & ~F.text.startswith("/"))
async def role_text_input(m: Message, db):
    key = (m.from_user.id, m.chat.id)
    state = ROLE_STATES.get(key)
    if not state:
        from aiogram.dispatcher.event.bases import SkipHandler
        raise SkipHandler
    if not await allowed(db, m.from_user.id):
        ROLE_STATES.pop(key, None)
        await m.answer("⛔ Недостаточно прав.")
        return
    step = state.get("step")
    if step == "create":
        name = (m.text or "").strip()
        if not re.fullmatch(r"[A-Za-zА-Яа-яЁё0-9_-]{2,24}", name):
            await m.answer("Название должно быть 2–24 символа: буквы, цифры, _ или дефис.")
            return
        name = name.lower()
        async with db.pool.acquire() as c:
            try:
                row = await c.fetchrow(
                    "INSERT INTO roles(name,permissions,is_system) VALUES($1,'{}'::jsonb,FALSE) RETURNING id",
                    name
                )
            except Exception as exc:
                if "unique" in str(exc).lower():
                    await m.answer("Роль с таким названием уже есть. Введи другое.")
                    return
                raise
        ROLE_STATES.pop(key, None)
        await m.answer(f"✦ <b>Роль создана</b>\n<b>{html.escape(name)}</b> автоматически добавлена в меню выдачи.", reply_markup=role_menu_keyboard(await db.is_owner(m.from_user.id)))
        return
    if step in ("assign_target", "remove_target"):
        target_id, full_name = await role_target(m, db, None if m.reply_to_message else (m.text or "").strip())
        if not target_id:
            return
        if target_id == await db.get_owner():
            await m.answer("Нельзя менять роль владельца.")
            return
        if target_id == m.from_user.id:
            await m.answer("Нельзя менять собственную роль через это меню.")
            return
        if step == "remove_target":
            if not await db.is_owner(m.from_user.id):
                async with db.pool.acquire() as c:
                    current = await c.fetchrow(
                        """SELECT r.permissions FROM user_roles ur JOIN roles r ON r.id=ur.role_id
                           WHERE ur.telegram_id=$1""", target_id
                    )
                target_permissions = {k for k, v in (json_object(current["permissions"]) if current else {}).items() if v}
                actor_permissions = set((await db.permissions(m.from_user.id)).keys())
                if not target_permissions.issubset(actor_permissions):
                    await m.answer("Нельзя снимать роль с правами выше твоих.")
                    return
            async with db.pool.acquire() as c:
                result = await c.execute("DELETE FROM user_roles WHERE telegram_id=$1", target_id)
            ROLE_STATES.pop(key, None)
            await db.log(m.from_user.id, "role_removed", m.chat.id, target_id)
            await m.answer(
                f"Роль снята у <a href=\"tg://user?id={target_id}\">{html.escape(full_name or str(target_id))}</a>."
                if not result.endswith(" 0") else "У этого пользователя не было роли.",
                reply_markup=role_menu_keyboard(await db.is_owner(m.from_user.id))
            )
            return
        if target_id == m.from_user.id:
            await m.answer("Нельзя менять собственную роль через это меню.")
            return
        state["target"] = {"id": target_id, "name": full_name or str(target_id)}
        state["step"] = "choose_role"
        async with db.pool.acquire() as c:
            rows = await c.fetch("SELECT id,name FROM roles WHERE name <> 'owner' ORDER BY is_system DESC,name")
        buttons = [[(r["name"], f"role:select:{r['id']}")] for r in rows[:40]]
        buttons.append([("❌ Отмена", "role:cancel")])
        await m.answer(
            f"Выбери роль для <a href=\"tg://user?id={target_id}\">{html.escape(full_name or str(target_id))}</a>:",
            reply_markup=kb(buttons)
        )


@router.message(Command("setrole"))
async def set_role(m: Message, db, bot):
    if not await allowed(db, m.from_user.id):
        await m.answer("⛔ Недостаточно прав.")
        return
    p = (m.text or "").split(maxsplit=2)
    raw = p[1] if len(p) > 1 else None
    role_name = p[2].lower() if len(p) > 2 else None
    if m.reply_to_message and len(p) == 2:
        role_name = p[1].lower()
        raw = None
    if not role_name:
        await m.answer("Использование: /setrole @username роль (или ответом: /setrole роль)")
        return
    user_id, full_name = await role_target(m, db, raw)
    if not user_id:
        return
    if role_name == "owner" or user_id == await db.get_owner() or user_id == m.from_user.id:
        await m.answer("Нельзя назначить роль владельца или менять собственную роль.")
        return
    async with db.pool.acquire() as c:
        role = await c.fetchrow("SELECT id,permissions FROM roles WHERE name=$1", role_name)
        if not role:
            await m.answer("Такой роли нет. Посмотри /roles.")
            return
        role_permissions = {k for k, v in json_object(role["permissions"]).items() if v and k in PERMISSIONS}
        actor_permissions = set((await db.permissions(m.from_user.id)).keys())
        if not await db.is_owner(m.from_user.id) and not role_permissions.issubset(actor_permissions):
            await m.answer("Нельзя выдать роль с правами выше твоих.")
            return
        await c.execute(
            """INSERT INTO user_roles(telegram_id,role_id,assigned_by)
               VALUES($1,$2,$3) ON CONFLICT(telegram_id,role_id) DO UPDATE SET
               assigned_by=EXCLUDED.assigned_by,assigned_at=NOW()""",
            user_id, role["id"], m.from_user.id
        )
    await db.log(m.from_user.id, "role_assigned", m.chat.id, user_id, {"role": role_name})
    await m.answer(f'✦ Роль <b>{html.escape(role_name)}</b> назначена пользователю <a href="tg://user?id={user_id}">{html.escape(full_name or str(user_id))}</a>.')


@router.message(Command("delrole"))
async def del_role(m: Message, db):
    if not await allowed(db, m.from_user.id):
        await m.answer("⛔ Недостаточно прав.")
        return
    p = (m.text or "").split(maxsplit=1)
    raw = p[1] if len(p) > 1 else None
    user_id, full_name = await role_target(m, db, raw)
    if not user_id:
        return
    if user_id == await db.get_owner() or user_id == m.from_user.id:
        await m.answer("Нельзя снимать роль у владельца или менять собственную роль.")
        return
    if not await db.is_owner(m.from_user.id):
        async with db.pool.acquire() as c:
            current = await c.fetchrow(
                """SELECT r.permissions FROM user_roles ur JOIN roles r ON r.id=ur.role_id
                   WHERE ur.telegram_id=$1""", user_id
            )
        target_permissions = {k for k, v in json_object((current or {}).get("permissions")).items() if v}
        actor_permissions = set((await db.permissions(m.from_user.id)).keys())
        if not target_permissions.issubset(actor_permissions):
            await m.answer("Нельзя снимать роль с правами выше твоих.")
            return
    async with db.pool.acquire() as c:
        result = await c.execute("DELETE FROM user_roles WHERE telegram_id=$1", user_id)
    await db.log(m.from_user.id, "role_removed", m.chat.id, user_id)
    mention = f'<a href="tg://user?id={user_id}">{html.escape(full_name or str(user_id))}</a>'
    await m.answer(f"✦ Роль снята у {mention}." if not result.endswith(" 0") else f"У {mention} не было роли.")
