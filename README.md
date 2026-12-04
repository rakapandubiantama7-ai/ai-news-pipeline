# AI News Pipeline — source-grounded, human-approved

A daily GitHub Actions job that turns 10 RSS/Atom feeds into a **bilingual (EN/ID) news draft** using the Gemini API, with a **separate fact-check pass** and **human approval** before anything is published.

Built solo for my bilingual tech newsroom site (Cloudflare Pages).

## How it works

```mermaid
flowchart LR
  A[10 RSS / Atom feeds<br/>last 72h] --> B[Gemini: pick 16<br/>most relevant]
  B --> C[Fetch original<br/>article text]
  C --> D[Gemini: write EN + ID item<br/>ONLY from source text]
  D --> E[Gemini: fact-check pass<br/>title + summary vs source]
  E --> F[drafts/Draft YYYY-MM-DD.md<br/>max 10 items]
  F --> G[Telegram notification]
  G --> H{Human approves?}
  H -- yes --> I[Publish]
```

**Design choices**
- **No hallucinated facts:** the writer prompt only sees the fetched source text; a second, independent call verifies every headline and summary against it. Items that fail are dropped.
- **Model fallback:** rotates across several Gemini models on 429/503/404, with back-off rounds, so a free-tier quota spike doesn't kill the daily run.
- **Dedup + noise filter:** skips titles used in the last 7 drafts, drops GitHub pre-releases (rc/beta/nightly), max one release per project.
- **Stdlib only:** no dependencies; runs on a stock `ubuntu-latest` runner in under 35 minutes.
- **Secrets stay out of code:** API key sent in the `x-goog-api-key` header, all credentials come from GitHub Actions secrets.

## Run it

1. Fork, then add **Actions secrets**: `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (optional; without them it prints the message instead). Optional variable: `GEMINI_MODEL`.
2. Actions → **Daily AI news draft** → *Run workflow*. The draft is committed to `drafts/`.

Local run (Python 3.12+):
```bash
cp .env.example .env   # fill in your own key
set -a; . ./.env; set +a
python scripts/news_draft.py
```

## Stack
Python (stdlib) · Gemini API · GitHub Actions · Telegram Bot API · RSS/Atom
