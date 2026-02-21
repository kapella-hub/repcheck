# Bots

Platform adapters should be thin.

Responsibilities:
- ingest posts/mentions
- extract images + basic metadata
- call core pipeline (`repcheck.services.*`)
- post reply / DM

Avoid:
- embedding business logic in the bot layer
