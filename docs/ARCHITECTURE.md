# RepCheck Architecture

## High-level flow

**Inbound (Twitter/Reddit mention/post)** → **extract images + metadata** → **vision analysis** (OpenAI Vision + structured prompt) → **score + verdict** →
- **Free path:** post short reply (pass/fail/inconclusive + 1–3 tells)
- **Paid path:** create Stripe Checkout → on webhook success generate PDF report → deliver link (DM/comment)

## Components

### 1) Platform bots (adapters)
- `repcheck.bots.twitter_bot`: listens for mentions/keywords, fetches images, posts reply/DM
- `repcheck.bots.reddit_bot`: monitors subreddit streams, handles comments and modmail

### 2) Vision pipeline
- `repcheck.services.vision`:
  - image preprocessing (resize, strip metadata, compose multi-image payload)
  - OpenAI call (vision model)
  - returns *structured JSON* with: detected watch type, visible tells, missing shots, confidence

### 3) Scoring + flaw DB
- `repcheck.db.flaws`: curated set of known tells per brand/model (e.g., crown guards shape, date font)
- scoring combines:
  - model’s extracted “tells”
  - overlap with known flaw patterns
  - penalties for low-quality / missing key angles

### 4) Report generator
- `repcheck.services.report_pdf` (ReportLab):
  - narrative summary
  - evidence section (cropped callouts)
  - confidence + what would change verdict
  - watermark + shareable link

### 5) Payments
- `repcheck.services.payments` (Stripe):
  - create checkout session
  - webhook handler
  - idempotency keys + order state

## Data storage (MVP)
Start simple:
- SQLite for dev, Postgres in prod
- tables: `analysis_requests`, `analyses`, `payments`, `deliveries`, `appeals`

## Non-goals (MVP)
- fully automated movement analysis
- guarantees / legal attestation

## Operational notes
- Always store *only* what’s needed (images may be transient).
- Log prompts + model version for reproducibility.
- Provide appeal workflow to reduce false positives.
