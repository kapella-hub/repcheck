# Railway deployment

## Notes
- Railway can run a Dockerfile-based service easily.
- Prefer Railway Postgres/Redis add-ons for convenience (or skip until code needs them).

## Steps
1) Create a new project in Railway and connect this repo.
2) Add a **Service** from repo.
3) Set variables (Project → Variables):
   - `OPENAI_API_KEY`
   - `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET`
   - Optional: `REPCHECK_ENV=prod`
4) If you add Railway Postgres later, set/use `DATABASE_URL` from the add-on.

## Storage
The bot stores its `since_id` in a local JSON file.
- Railway’s filesystem is **ephemeral** on many tiers.
- For reliability, store state in Redis/Postgres once implemented.

For now, if ephemeral storage is acceptable, keep `--state-path /data/...` and mount a volume if your plan supports it.
