from aiogram import BaseMiddleware
from aiogram.types import Message

class UserTracker(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if isinstance(event, Message) and event.chat.type in ("group", "supergroup") and event.from_user:
            db = data.get("db")
            if db and db.pool:
                try:
                    async with db.pool.acquire() as conn:
                        await conn.execute(
                            """INSERT INTO chat_users(chat_id,user_id,full_name,username,last_seen)
                               VALUES($1,$2,$3,$4,NOW())
                               ON CONFLICT(chat_id,user_id) DO UPDATE SET
                               full_name=EXCLUDED.full_name, username=EXCLUDED.username,last_seen=NOW()""",
                            event.chat.id,event.from_user.id,event.from_user.full_name,event.from_user.username)
                except Exception:
                    pass
        return await handler(event, data)
