import asyncio
import logging
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from app.config import settings
from app.db import Database
from app.handlers import common, owner, moderation, roles
from app.antiflood import AntiFlood
from app.content_guard import ContentGuard, AntiRaid, router as content_guard_router
from app.user_tracker import UserTracker

async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bot=Bot(settings.bot_token,default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    db=Database(settings.database_url)
    try:
        await db.connect()
        await db.initialize(settings.initial_owner_id)
        dp=Dispatcher()
        dp["db"]=db
        anti_raid = AntiRaid()
        dp["anti_raid"] = anti_raid
        dp.message.middleware(UserTracker())
        dp.message.middleware(ContentGuard())
        dp.message.middleware(AntiFlood())
        dp.include_router(owner.router)
        dp.include_router(common.router)
        dp.include_router(roles.router)
        dp.include_router(moderation.router)
        dp.include_router(content_guard_router)
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot,allowed_updates=dp.resolve_used_update_types())
    finally:
        await db.close()
        await bot.session.close()

if __name__=="__main__":
    asyncio.run(main())
