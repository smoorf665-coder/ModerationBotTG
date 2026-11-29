import time
from collections import defaultdict, deque
from aiogram import BaseMiddleware
from aiogram.types import Message
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

class AntiFlood(BaseMiddleware):
    def __init__(self):
        self.events=defaultdict(deque)

    async def __call__(self, handler, event, data):
        if not isinstance(event,Message) or not event.from_user or event.chat.type=="private":
            return await handler(event,data)
        if event.text and event.text.startswith("/"):
            return await handler(event,data)
        db=data.get("db"); bot=data.get("bot")
        if db is None or bot is None:
            return await handler(event,data)
        try:
            async with db.pool.acquire() as c:
                cfg=await c.fetchrow("SELECT * FROM chat_settings WHERE chat_id=$1",event.chat.id)
            if cfg and not cfg["antiflood_enabled"]:
                return await handler(event,data)
            maximum=cfg["max_messages"] if cfg else 6
            interval=cfg["interval_seconds"] if cfg else 8
            member=await bot.get_chat_member(event.chat.id,event.from_user.id)
            if member.status in (ChatMemberStatus.CREATOR,ChatMemberStatus.ADMINISTRATOR):
                return await handler(event,data)
        except Exception:
            # If configuration or member lookup fails, do not block normal chat messages.
            return await handler(event,data)
        key=(event.chat.id,event.from_user.id)
        now=time.monotonic()
        q=self.events[key]
        while q and now-q[0]>interval:
            q.popleft()
        q.append(now)
        if len(q)<=maximum:
            return await handler(event,data)
        q.clear()
        try:
            await event.delete()
            await event.answer("⏳ Не отправляйте сообщения слишком часто.")
        except (TelegramBadRequest,TelegramForbiddenError):
            pass
        return None
