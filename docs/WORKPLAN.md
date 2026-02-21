# Workplan / agent map

## Architect
- finalize MVP architecture + interfaces between bot → analysis → payments → report
- decide storage strategy (DB schema + object storage)
- decide queue (RQ/Celery/Arq) vs simple worker loop

## Coder
- implement `services/vision.py` returning typed `pydantic` models
- implement Twitter bot MVP (mention listener + reply)
- implement Reddit bot (stream comments/posts)

## UI/UX Engineer (PDF)
- define PDF layout: 1-page summary + evidence pages
- define watermark/branding + shareable snippet

## DevOps
- pick deploy target (Fly/Render/Railway)
- write Dockerfile + Procfile/compose
- set secrets, webhooks, and worker/bot process types

## COO / PM (this doc)
- keep scope honest; enforce transparency + appeals flow
- define success metrics: reply latency, inconclusive rate, paid conversion, appeal overturn rate
