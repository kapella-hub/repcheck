# RepCheck

RepCheck is a watch-authentication bot for Twitter/X and Reddit.

- **Free**: public pass/fail verdict + short explanation (optimized for virality)
- **Paid ($3)**: detailed, watermarked PDF report with specific replica indicators

> Goal: be snarky-but-helpful, transparent about uncertainty, and clearly separate *what we see* from *what we infer*.

## What’s in this repo

- `src/repcheck/` — core library (vision analysis, scoring, report generation)
- `src/repcheck/bots/` — platform adapters (Twitter/X + Reddit)
- `src/repcheck/services/` — integrations (OpenAI Vision, Stripe, PDF)
- `src/repcheck/db/` — replica flaw database + schema
- `docs/` — architecture, roadmap, deployment, brand voice
- `infra/` — deployment artifacts (Docker, Fly/Render/etc.)

## Quickstart (dev)

1. Create env file:

```bash
cp .env.example .env
```

2. Install:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -e .
```

3. Run a dry-run analysis:

```bash
repcheck analyze --image path/to/watch.jpg --brand rolex --model submariner
```

## Docs

- [Architecture](docs/ARCHITECTURE.md)
- [Roadmap](docs/ROADMAP.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Brand voice](docs/BRAND_VOICE.md)

## Safety / honesty policy

- Never claim certainty from a single photo.
- Always list required missing shots (rehaut, clasp code, movement, etc.).
- Prefer “*likely replica*” / “*inconclusive*” over false confidence.

## License

TBD (recommend MIT for code + separate license for flaw database).