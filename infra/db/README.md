# Database migrations & backups

Current MVP doesn’t ship DB migrations yet (no ORM/Alembic in repo), but the deployment layout assumes Postgres will be used for:
- curated “known tells” / flaw database
- idempotency keys, processed-mention tracking
- billing records / Stripe webhook state (recommended)

## Recommended migration approach
- Add **SQLAlchemy + Alembic** when DB models land.
- Run migrations at deploy time (CI/CD or release phase).

## Backups (Postgres)
### Minimum viable backup
- Nightly `pg_dump` to an object store (S3 / Backblaze B2 / R2).
- Keep 7–30 days of retention.

### Example: local pg_dump
See `backup.sh` for a simple script that dumps to a file.

### Fly Postgres
Fly provides built-in snapshots/backups depending on plan; still consider offsite dumps for safety.

### Railway Postgres
Railway offers backups on some plans; verify your tier.

