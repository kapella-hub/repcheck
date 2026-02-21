# RepCheck Ops Guide

This document is for running RepCheck as a 24/7 bot (budget-conscious) with clear deploy + troubleshooting steps.

## What runs 24/7
- **Worker/bot**: `repcheck bot twitter` (polls mentions, replies)
- Optional (future): Redis queue + Postgres database

## Secrets / configuration
RepCheck uses **environment variables** only (no secrets in repo).

Required today:
- `OPENAI_API_KEY`
- `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET`

Optional:
- `OPENAI_MODEL_VISION` (default in `.env.example`)
- `REPCHECK_ENV` (`dev`/`prod`)
- Stripe variables (when webhook server is added)

See also: `docs/API_KEYS.md` and `.env.example`.

## Local (non-docker)
```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
# fill .env
repcheck config doctor
repcheck bot twitter
```

## Docker (production-like)
### Build/run the bot image
```bash
docker build --target prod -t repcheck:local .
docker run --rm --env-file .env repcheck:local repcheck config doctor
```

### Docker Compose (bot + redis + postgres)
```bash
cp .env.example .env
# fill in secrets

docker compose up -d --build

docker compose logs -f repcheck-bot
```

Notes:
- The bot stores a `since_id` state JSON in `/data` (named volume `repcheck-data`).
- Redis/Postgres are included for the planned queue/DB features, even if current code doesn’t use them yet.

## Fly.io deployment (recommended low-ops)
Templates are in `infra/fly/`.

High-level:
```bash
fly apps create repcheck
fly volumes create repcheck_data --size 1 --region sea
fly secrets set OPENAI_API_KEY=... X_API_KEY=... X_API_SECRET=... X_ACCESS_TOKEN=... X_ACCESS_TOKEN_SECRET=...
fly deploy --config infra/fly/fly.toml
```

Monitoring:
```bash
fly status
fly logs
```

## Railway deployment (quick start, watch for ephemeral disk)
Templates are in `infra/railway/`.

- Connect repo
- Deploy Dockerfile
- Add environment variables

Warning:
- The bot state file may be lost if the filesystem is ephemeral on your plan.
- Long-term: store state in Redis/Postgres.

## Database migrations (future)
When you add Postgres-backed features:
- Add `SQLAlchemy + Alembic`
- Run migrations in CI/CD before starting the worker (or in a release phase)

## Backups
If/when Postgres is used:
- Start with nightly `pg_dump` to object storage.
- Keep at least 7 days retention.

Helper: `infra/db/backup.sh`
```bash
DATABASE_URL=postgresql://... ./infra/db/backup.sh
```

## Monitoring & alerts
Minimum (free/cheap):
- **Provider logs** (Fly/Railway)
- **Health checks**: container health uses `repcheck config doctor` (ensures secrets exist)

Recommended:
- Uptime monitor pinging provider status page or health mechanism
- Error reporting (Sentry) once webhooks/server exist

## Scaling
- For Twitter polling, start with **1 worker** to avoid duplicate replies.
- If you later add a job queue:
  - move polling -> enqueue jobs
  - scale worker replicas >1
  - store idempotency keys in Postgres/Redis

## Troubleshooting

### Bot is restarting / unhealthy
- Check logs:
  - Docker: `docker compose logs -f repcheck-bot`
  - Fly: `fly logs`
- Most common cause: missing env vars.
  - Run `repcheck config doctor` in the running environment.

### Vision calls failing
- Confirm `OPENAI_API_KEY` is set
- Confirm the configured model exists (`OPENAI_MODEL_VISION`)

### Twitter auth errors
- Confirm all `X_*` keys are set
- Confirm the app permissions allow reading mentions + posting replies

### High costs
- Reduce polling frequency (e.g. `--poll-interval 60`)
- Use a cheaper vision model (`OPENAI_MODEL_VISION=gpt-4.1-mini` is already cost-aware)
- Cache results / deduplicate processing when DB is added

## Cost breakdown (rule-of-thumb)
Compute:
- Fly.io: 1 small shared CPU VM (256MB) is usually enough for polling + occasional OpenAI calls.

Storage:
- Fly volume: 1GB minimal for state.

DB/Cache:
- Skip Postgres/Redis until the code needs it (cheapest path).
- When needed, start with managed add-ons (Fly Postgres / Railway Postgres) and a single Redis instance.

API:
- OpenAI vision calls dominate variable cost.
- Twitter/X API pricing depends on your tier.
