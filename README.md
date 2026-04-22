# Daily Job Hunt

An automated pipeline that scrapes LinkedIn for data analyst roles, scores them against a candidate profile using Claude, and delivers a daily email digest.

## Pipeline stages

| Stage | Script | Output |
|-------|--------|--------|
| 1 — Scrape | `scraper/apify_scraper.py` | `data/raw_jobs.json` |
| 2 — Score | `scorer/score_jobs.py` | `data/scored_jobs.json` |
| 3 — Notify | `notifier/send_email.py` | Email digest |

The pipeline runs automatically Monday–Friday at 8 AM Eastern via `.github/workflows/daily_job_hunt.yml`.

## Setup

### Required GitHub Actions secrets

| Secret | Description |
|--------|-------------|
| `APIFY_TOKEN` | Apify API token (for LinkedIn scraper) |
| `ANTHROPIC_API_KEY` | Anthropic API key (for scoring) |
| `GMAIL_EMAIL` | Gmail address to send from |
| `GMAIL_APP_PASSWORD` | 16-char Gmail App Password |

### Install dependencies

```bash
pip install -r requirements.txt
```

## Running stages manually

```bash
# Stage 1: Scrape
APIFY_TOKEN=... python scraper/apify_scraper.py

# Stage 2: Score
ANTHROPIC_API_KEY=... python scorer/score_jobs.py

# Stage 3: Send email
GMAIL_EMAIL=... GMAIL_APP_PASSWORD=... python notifier/send_email.py --jobs data/scored_jobs.json
```
