# ModerationBot

Telegram chat moderation bot built with Python, aiogram 3 and PostgreSQL.

## Environment variables

- `BOT_TOKEN` — token from BotFather.
- `DATABASE_URL` — PostgreSQL connection string supplied by the hosting provider.
- `INITIAL_OWNER_ID` — your numeric Telegram user ID, required only on the first database initialization.

Do not commit `.env` or publish your bot token.

## Run locally

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

## EthioDeploy

Create a Python Background Worker, connect this repository, and set the start command to:

```bash
python main.py
```

Add the three environment variables in the service settings. Attach a PostgreSQL database and use its connection string as `DATABASE_URL`.

## Current foundation

- PostgreSQL schema and connection pool.
- Internal owner independent from BotFather ownership.
- Owner transfer request with recipient confirmation.
- System roles and JSON permissions foundation.
- Warning command and moderation audit log.

This is the initial foundation. Add Telegram group administrator rights to the bot before testing moderation commands.
