# RepCheck Roadmap

## MVP (Twitter/X first)
1. Bot listens for mentions like `@repcheck legit?` + images
2. Vision pipeline returns:
   - verdict: PASS / FAIL / INCONCLUSIVE
   - confidence (0–100)
   - top tells (1–3)
   - missing shots checklist
3. Bot replies publicly with short verdict + CTA to paid report

## v0.2 (Paid report)
- Stripe Checkout for $3 report
- Webhook triggers PDF generation
- Delivery via DM / comment with expiring link

## v0.3 (Reddit)
- PRAW integration
- Subreddit allowlist
- Mod tools (spam prevention, rate limits)

## v0.4 (Flaw DB + learning loop)
- curated flaw database seeded for: Rolex, Omega, AP (top models)
- admin workflow for adding new tells

## v0.5 (Appeals + transparency)
- appeal/dispute form
- publish anonymized stats (accuracy, inconclusive rate)

## v1.0
- multi-image callouts in PDF
- watch “leaderboard” + monthly report
- scalable queue worker architecture
