# FrostyVibe Moderation Bot

Telegram group moderation bot built with Python, aiogram 3 and PostgreSQL.

## Features
- Reply-based warnings, warning list/removal, mute/unmute, ban/unban, kick.
- Temporary mute and ban durations: `10m`, `2h`, `1d`, `1w`.
- Moderation audit log.
- Internal owner independent from BotFather and confirmed owner transfer.
- System roles: owner, deputy, moderator, helper; role assignment commands.
- Inline control panel.
- Configurable anti-flood with conservative delete-only behavior.
- Additive, idempotent PostgreSQL initialization; existing records are retained.

## Environment
Set `BOT_TOKEN`, `DATABASE_URL`, and `INITIAL_OWNER_ID` in EthioDeploy. INITIAL_OWNER_ID is needed only for a completely empty database. Never commit secrets.

## Deploy
Background Worker start command: `python main.py`.
The bot needs group administrator permissions to delete messages, restrict members and ban members.

## Commands
- `/warn reason`, `/warnings`, `/unwarn ID` — reply to a user's message.
- `/mute 10m reason`, `/unmute` — reply to a user's message.
- `/ban 1d reason`, `/unban`, `/kick reason` — reply to a user's message.
- `/modlog` — recent group actions.
- `/roles`, `/setrole TELEGRAM_ID ROLE`, `/delrole TELEGRAM_ID`.
- `/antiflood on|off`, `/floodlimit 6 8`.
- `/panel`, `/help`, `/owner`, `/transfer_owner TELEGRAM_ID`.

## Important limitations
- Anti-flood currently deletes bursts; it does not automatically punish users.
- Unmute restores the group's default permissions and cannot preserve custom restrictions that existed before the bot's mute.
- Moderation targets must be selected by replying to a message.
- Validate all features in a separate test group before replacing another moderation bot.
