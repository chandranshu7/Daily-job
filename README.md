# Daily Job Hunt

An automated pipeline that scrapes LinkedIn for data analyst roles, scores them against a candidate profile using Claude, tailors resumes for top matches, and delivers a daily email digest.

## Pipeline stages

| Stage | Script | Output |
|-------|--------|--------|
| 1 — Scrape | `scraper/apify_scraper.py` | `data/raw_jobs.json` |
| 2 — Score | `scorer/score_jobs.py` | `data/scored_jobs.json` |
| 3 — Tailor | `tailor/tailor_resume.py` | `output/resumes/*.md` + `*.docx`, `data/tailored_resumes.json` |
| 4 — Notify | `notifier/send_email.py` | Email digest with tailored resume notes |

The pipeline runs automatically Monday–Friday at 8 AM Eastern via `.github/workflows/daily_job_hunt.yml`.

## Setup

### Required GitHub Actions secrets

| Secret | Description |
|--------|-------------|
| `APIFY_TOKEN` | Apify API token (for LinkedIn scraper) |
| `ANTHROPIC_API_KEY` | Anthropic API key (for scoring + tailoring) |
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

# Stage 3: Tailor resumes
ANTHROPIC_API_KEY=... python tailor/tailor_resume.py --jobs data/scored_jobs.json --threshold 7

# Stage 4: Send email
GMAIL_EMAIL=... GMAIL_APP_PASSWORD=... python notifier/send_email.py \
  --jobs data/scored_jobs.json \
  --tailored data/tailored_resumes.json
```

## Stage 4 — Resume tailoring

`tailor/tailor_resume.py` automatically produces a tailored version of your base resume for every job that scores **7/10 or above**.

**What it does:**

1. Reads `data/scored_jobs.json` and filters to jobs above the score threshold (default: 7)
2. For each qualifying job, calls Claude Opus with the full base resume and job description
3. Claude reorders bullet points to lead with the most relevant ones, and adjusts wording to match the job's terminology — without fabricating any new skills or experience
4. Saves each tailored resume as both:
   - `output/resumes/YYYY-MM-DD_{Company}_{Title}.md`
   - `output/resumes/YYYY-MM-DD_{Company}_{Title}.docx`
5. Writes a summary to `data/tailored_resumes.json`, which the notifier reads to add a "Tailored resume generated: {filename}" note to each job in the email

**Running manually:**

```bash
python tailor/tailor_resume.py --jobs data/scored_jobs.json --threshold 7
```

Options:

| Flag | Default | Description |
|------|---------|-------------|
| `--jobs` | `data/scored_jobs.json` | Path to scored jobs file |
| `--threshold` | `7` | Minimum score to tailor for |
| `--base-resume` | `resumes/base_resume.md` | Path to base resume markdown |
| `--output-dir` | `output/resumes` | Directory for generated resumes |

**DOCX formatting:**

- Clean black-and-white — no colours, no borders on the page
- Role title left-aligned with date right-aligned on the same line (tab stop)
- Company/location as italic subtitle on the line below
- Black horizontal rule below each section heading
- LinkedIn URL is hyperlinked

**Guardrails:**

- Never fabricates skills or experience
- Falls back to the unmodified base resume if the Claude response is too short (< 200 chars) or doesn't start with a heading
- Exponential backoff on rate limit errors (up to 5 retries)
- 2-second delay between API calls when 5+ jobs qualify

## Base resume

Edit `resumes/base_resume.md` to update your resume. The file uses standard markdown:

```markdown
# Your Name

email@example.com | [LinkedIn](https://linkedin.com/in/yourprofile) | City, Country

## Education

**Degree** | Start – End
*University · GPA: X.X/4.0*

## Skills

- **Category:** skill1, skill2

## Work Experience

**Company — Role** | Start – End
*City, Country*

- Bullet point

## Projects

- **Project** — description

## Certifications

- Certification name
```
