# Deployment Guide (Draft)

Target: run bots + webhook + worker.

## Suggested minimal architecture
- **Web**: FastAPI app for Stripe webhooks + report download links
- **Worker**: background process for analysis + PDF generation
- **Bot**: Twitter/X stream + Reddit stream
- **DB**: Postgres
- **Object storage**: S3-compatible (store PDFs; avoid storing raw images long-term)

## Environments
- `dev`: local SQLite, local webhook forwarder
- `prod`: Postgres + S3, secrets in platform vault

## Secrets
Set via environment variables (see `.env.example`).

## Observability
- structured logs with request_id
- store model version + prompt hash

## Rate limiting / abuse
- per-user cooldown
- allowlist subreddits
- blocklist spam keywords
