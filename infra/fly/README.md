# Fly.io deployment

## Why Fly
- Good free/low-cost baseline for a single always-on worker
- Easy to scale to multiple machines later

## Setup

1) Install + auth:
```bash
brew install flyctl  # or see Fly docs for your OS
fly auth login
```

2) Create the app (or edit `fly.toml` first):
```bash
cd /path/to/repcheck
fly apps create repcheck
```

3) Create a volume for bot state:
```bash
fly volumes create repcheck_data --size 1 --region sea
```

4) Set secrets (never commit these):
```bash
fly secrets set \
  OPENAI_API_KEY=... \
  X_API_KEY=... \
  X_API_SECRET=... \
  X_ACCESS_TOKEN=... \
  X_ACCESS_TOKEN_SECRET=...
```

5) Deploy:
```bash
fly deploy
```

## Database
MVP doesn’t require Postgres (current code doesn’t query it yet). When you add it:
- Use **Fly Postgres** for low ops overhead:
  ```bash
  fly postgres create --name repcheck-pg --region sea --vm-size shared-cpu-1x --volume-size 1
  fly postgres attach --app repcheck repcheck-pg
  ```
- This creates `DATABASE_URL` automatically.

## Logs / monitoring
```bash
fly logs
fly status
```
