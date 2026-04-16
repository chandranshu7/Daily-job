"""
daily_job_digest.py
-------------------
Scrapes LinkedIn for data analyst jobs posted in the past 24h,
scores each one against a hardcoded resume using the Claude API,
filters to Canada-based or remote-eligible roles with fit ≥ 6/10,
and sends a formatted HTML digest email via Gmail SMTP.

Required environment variables (set as GitHub Actions secrets):
  APIFY_TOKEN          – your Apify API token
  ANTHROPIC_API_KEY    – your Anthropic API key
  GMAIL_EMAIL          – your Gmail address (chandranshuverma79@gmail.com)
  GMAIL_APP_PASSWORD   – 16-char Gmail App Password (NOT your login password)
"""

import os
import sys
import time
import json
import smtplib
import requests
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import anthropic

# ─── Config ───────────────────────────────────────────────────────────────────

APIFY_TOKEN        = os.environ["APIFY_TOKEN"]
ANTHROPIC_API_KEY  = os.environ["ANTHROPIC_API_KEY"]
GMAIL_EMAIL        = os.environ["GMAIL_EMAIL"]
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]
TO_EMAIL           = os.environ.get("TO_EMAIL", GMAIL_EMAIL)

ACTOR_ID      = "curious_coder~linkedin-jobs-scraper"
LINKEDIN_URL  = (
    "https://www.linkedin.com/jobs/search/"
    "?keywords=data%20analyst"
    "&location=Canada"
    "&f_TPR=r86400"   # past 24 hours
    "&position=1&pageNum=0"
)
JOB_COUNT     = 25
MIN_FIT_SCORE = 6

# ─── Location filter: Canada or Remote ────────────────────────────────────────

CANADA_KEYWORDS = {
    "canada", "ontario", "british columbia", "alberta", "quebec", "manitoba",
    "saskatchewan", "nova scotia", "new brunswick", "bc",
    "toronto", "vancouver", "montreal", "ottawa", "calgary", "edmonton",
    "winnipeg", "halifax", "waterloo", "kitchener", "mississauga", "brampton",
}

def _job_region(job: dict) -> str:
    """Return '🍁 Canada' or '🌐 Remote', or '' if neither."""
    location = (job.get("location") or "").lower()
    title    = (job.get("title") or "").lower()
    desc     = (job.get("descriptionText") or "").lower()[:300]

    if any(kw in location for kw in CANADA_KEYWORDS):
        return "🍁 Canada"
    if "remote" in location or "remote" in title or "work from home" in desc:
        return "🌐 Remote"
    return ""

def filter_canada_or_remote(jobs: list[dict]) -> list[dict]:
    """Keep only jobs in Canada or explicitly remote-eligible."""
    kept, dropped = [], []
    for j in jobs:
        region = _job_region(j)
        if region:
            j["_region"] = region
            kept.append(j)
        else:
            dropped.append(j)
    print(f"  Location filter: kept {len(kept)}, dropped {len(dropped)} (not Canada/Remote)")
    return kept

# ─── Chandranshu's resume (condensed for the scoring prompt) ──────────────────

RESUME_TEXT = """
Name: Chandranshu Verma
Education:
  - M.Eng Electrical & Computer Engineering, University of Ottawa (GPA 3.7/4.0)
  - B.Eng Computer Science Engineering, Chitkara University (GPA 9.8/10)

Skills:
  - Data Analysis: Python, SQL, Pandas, NumPy, EDA, Data Cleaning
  - Visualization: Power BI, Tableau, Excel, Power Query, Streamlit
  - Databases: PostgreSQL, MySQL, SQLite, DuckDB
  - Data Engineering: ETL, API Data Extraction, Web Scraping
  - ML/AI: Scikit-learn, NLP, LLMs, OpenAI API, Prompt Engineering
  - Backend: FastAPI, REST APIs, Node.js
  - Tools: Git, GitHub, Postman

Work Experience:
  Freelance — Data Analyst / Backend Developer (Jun 2025 – Dec 2025)
    - Built REST APIs with Node.js and Express.js for analytics dashboards
    - Queried and analyzed datasets with Python (Pandas) and SQL
    - Developed real-time data pipelines using WebSockets
    - Cleaned and transformed raw data (missing values, duplicates, inconsistencies)

  Jio Platforms Limited — Data Analyst Intern (Apr 2022 – Jun 2023)
    - Analyzed 100K+ operational/financial records across B2C and B2B units
    - Conducted EDA with Python, SQL, and Excel
    - Designed 4+ Tableau dashboards for supply chain and KPIs
    - Improved reporting accuracy by ~25% through data validation

Projects:
  - Canada Brief: AI news aggregation (FastAPI, PostgreSQL, Next.js, OpenAI API)
  - RealOrFake Detector: deepfake detection (~92% accuracy, EfficientNet-B4, ONNX)
  - MarketPulse AI: TSX equity screening (Gradient Boosting, DuckDB, Streamlit)

Certifications:
  - Google Advanced Data Analytics Professional
  - Data Science Specialization

Total relevant experience: ~2 years
"""

# ─── Step 1: Scrape LinkedIn jobs via Apify ───────────────────────────────────

def run_apify_actor():
    print("▶ Starting Apify LinkedIn scraper...")
    run_resp = requests.post(
        f"https://api.apify.com/v2/acts/{ACTOR_ID}/runs?token={APIFY_TOKEN}",
        json={
            "urls": [LINKEDIN_URL],
            "count": JOB_COUNT,
            "scrapeCompany": False,
        },
        timeout=30,
    )
    run_resp.raise_for_status()
    run_id = run_resp.json()["data"]["id"]
    print(f"  Run ID: {run_id}")
    return run_id


def wait_for_run(run_id: str, timeout_sec: int = 300) -> str:
    print("⏳ Waiting for scraper to finish...")
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        resp = requests.get(
            f"https://api.apify.com/v2/actor-runs/{run_id}?token={APIFY_TOKEN}",
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()["data"]
        status = data["status"]
        if status == "SUCCEEDED":
            dataset_id = data["defaultDatasetId"]
            print(f"  ✓ Succeeded. Dataset ID: {dataset_id}")
            return dataset_id
        if status in ("FAILED", "ABORTED", "TIMED-OUT"):
            raise RuntimeError(f"Apify run {run_id} ended with status: {status}")
        time.sleep(12)
    raise TimeoutError("Apify run did not finish within timeout")


def fetch_jobs(dataset_id: str) -> list[dict]:
    print("📥 Fetching job results...")
    resp = requests.get(
        f"https://api.apify.com/v2/datasets/{dataset_id}/items"
        f"?token={APIFY_TOKEN}&limit={JOB_COUNT}",
        timeout=30,
    )
    resp.raise_for_status()
    jobs = resp.json()
    print(f"  Retrieved {len(jobs)} jobs")
    return jobs

# ─── Step 2: Score jobs with Claude ──────────────────────────────────────────

BATCH_SIZE = 5  # Score 5 jobs per API call — prevents token truncation

def score_batch(client, jobs: list[dict], global_offset: int) -> list[dict]:
    """Score a small batch of jobs. Returns list of score dicts with global job_index."""
    jobs_block = ""
    for i, j in enumerate(jobs):
        desc = (j.get("descriptionText") or "")[:800]  # Shorter per-job to stay within limits
        jobs_block += (
            f"\n--- JOB {i} ---\n"
            f"Title: {j.get('title')}\n"
            f"Company: {j.get('companyName')}\n"
            f"Location: {j.get('location')}\n"
            f"Seniority: {j.get('seniorityLevel')}\n"
            f"Description:\n{desc}\n"
        )

    prompt = f"""You are a career coach scoring job listings against a candidate's resume.

RESUME:
{RESUME_TEXT}

JOBS:
{jobs_block}

For each job (JOB 0 through JOB {len(jobs)-1}), return a JSON array where each object has:
  - "job_index": integer (0-based, matching the JOB number above)
  - "score": integer 1-10
  - "seniority_stretch": true if the role requires 4+ years and candidate has ~2 years
  - "reason": one concise sentence (max 15 words) explaining the score

Scoring rubric:
- 8-10: Strong keyword overlap, appropriate seniority, domain fits well
- 6-7: Good overlap with 1-2 gaps; shortlistable with tailored resume
- 4-5: Moderate overlap but significant gaps in tools or experience
- 1-3: Wrong stack, too senior (5+ yrs), or clearly wrong domain

Candidate stack: Python, SQL, Pandas, Tableau, Power BI, FastAPI, PostgreSQL, ETL, EDA, ~2 yrs experience.
Gaps: no R, SAS, SPSS, Snowflake, SSIS, Oracle, Spark, dbt.

Return ONLY a valid JSON array with exactly {len(jobs)} objects. No markdown, no explanation."""

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=600,  # 5 jobs × ~120 tokens each = well within limit
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip()
    # Strip accidental markdown fences
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()

    batch_scores = json.loads(raw)

    # Remap local job_index (0-4) to global index
    for s in batch_scores:
        s["job_index"] = s["job_index"] + global_offset

    return batch_scores


def score_jobs(jobs: list[dict]) -> list[dict]:
    print("🤖 Scoring jobs with Claude API (batches of 5)...")
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    all_scores = []
    for batch_start in range(0, len(jobs), BATCH_SIZE):
        batch = jobs[batch_start : batch_start + BATCH_SIZE]
        batch_num = batch_start // BATCH_SIZE + 1
        total_batches = (len(jobs) + BATCH_SIZE - 1) // BATCH_SIZE
        print(f"  Batch {batch_num}/{total_batches} (jobs {batch_start}–{batch_start+len(batch)-1})...")

        try:
            scores = score_batch(client, batch, batch_start)
            all_scores.extend(scores)
        except (json.JSONDecodeError, Exception) as e:
            print(f"  ⚠️  Batch {batch_num} failed ({e}), assigning score 0 to those jobs")
            for i in range(len(batch)):
                all_scores.append({
                    "job_index": batch_start + i,
                    "score": 0,
                    "seniority_stretch": False,
                    "reason": "Scoring failed for this batch",
                })

        time.sleep(1)  # Brief pause between API calls

    # Merge scores back into job dicts
    score_map = {s["job_index"]: s for s in all_scores}
    enriched = []
    for i, job in enumerate(jobs):
        s = score_map.get(i, {})
        enriched.append({
            **job,
            "fit_score": s.get("score", 0),
            "seniority_stretch": s.get("seniority_stretch", False),
            "score_reason": s.get("reason", ""),
        })

    print(f"  ✓ Scored {len(enriched)} jobs across {len(jobs) // BATCH_SIZE + (1 if len(jobs) % BATCH_SIZE else 0)} batches")
    return enriched

# ─── Step 3: Build HTML email ─────────────────────────────────────────────────

def build_email_html(qualified: list[dict], all_jobs: list[dict]) -> str:
    today = datetime.now(timezone.utc).strftime("%B %d, %Y")
    skipped = [j for j in all_jobs if j.get("fit_score", 0) < MIN_FIT_SCORE]

    rows = ""
    for j in qualified:
        stretch_flag = " ⚠️" if j.get("seniority_stretch") else ""
        score = j["fit_score"]
        score_color = "#2d7a4f" if score >= 8 else "#8a5d00" if score >= 6 else "#a32d2d"
        link = j.get("link", "#")
        region = j.get("_region", "")
        region_color = "#1a5c2a" if "Canada" in region else "#1a3a5c"
        rows += f"""
        <tr>
          <td style="padding:12px 10px;border-bottom:1px solid #eee">
            <strong style="font-size:14px">{j.get('title','')}{stretch_flag}</strong><br>
            <span style="color:#666;font-size:13px">{j.get('companyName','')} · {j.get('location','')}</span><br>
            <span style="background:{region_color}18;color:{region_color};font-size:11px;font-weight:600;
              padding:2px 7px;border-radius:10px;display:inline-block;margin-top:3px">{region}</span>
          </td>
          <td style="padding:12px 10px;border-bottom:1px solid #eee;white-space:nowrap;font-size:13px;color:#888">
            {j.get('postedAt','')[:10]}
          </td>
          <td style="padding:12px 10px;border-bottom:1px solid #eee;text-align:center">
            <span style="background:{score_color}18;color:{score_color};font-weight:600;font-size:13px;
              padding:3px 10px;border-radius:20px;white-space:nowrap">{score}/10</span>
          </td>
          <td style="padding:12px 10px;border-bottom:1px solid #eee;font-size:12px;color:#555;max-width:180px">
            {j.get('score_reason','')}
          </td>
          <td style="padding:12px 10px;border-bottom:1px solid #eee">
            <a href="{link}" style="background:#1a1a2e;color:#fff;font-size:12px;font-weight:600;
              padding:5px 12px;border-radius:6px;text-decoration:none">Apply ↗</a>
          </td>
        </tr>"""

    skip_rows = ""
    for j in skipped[:8]:  # Show up to 8 skipped
        skip_rows += f"""
        <tr>
          <td style="padding:8px 10px;border-bottom:1px solid #f5f5f5;font-size:13px">
            {j.get('title','')} — {j.get('companyName','')}
          </td>
          <td style="padding:8px 10px;border-bottom:1px solid #f5f5f5;font-size:12px;color:#999">
            Score {j.get('fit_score',0)}/10 · {j.get('score_reason','')}
          </td>
        </tr>"""

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f7f7f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif">
  <div style="max-width:680px;margin:32px auto;background:#fff;border-radius:12px;overflow:hidden;
    border:1px solid #e8e8e4">

    <div style="background:#1a1a2e;padding:28px 32px">
      <p style="color:#9b9bbb;font-size:12px;margin:0 0 4px">Daily job digest · {today}</p>
      <h1 style="color:#fff;font-size:22px;font-weight:600;margin:0">Data Analyst · 🍁 Canada &amp; 🌐 Remote</h1>
      <p style="color:#9b9bbb;font-size:13px;margin:8px 0 0">
        {len(qualified)} shortlisted of {len(all_jobs)} Canada/Remote · fit score ≥ {MIN_FIT_SCORE}/10
      </p>
    </div>

    <div style="padding:24px 32px 8px">
      <p style="font-size:13px;color:#888;margin:0 0 16px">
        🍁 = Canada-based &nbsp;·&nbsp; 🌐 = Remote-eligible &nbsp;·&nbsp; ⚠️ = seniority stretch
      </p>
      <table width="100%" cellpadding="0" cellspacing="0"
        style="border-collapse:collapse;font-family:-apple-system,sans-serif">
        <thead>
          <tr style="background:#f7f7f5">
            <th style="text-align:left;padding:10px 10px;font-size:11px;font-weight:600;
              color:#999;text-transform:uppercase;letter-spacing:.05em">Role · Company</th>
            <th style="text-align:left;padding:10px 10px;font-size:11px;font-weight:600;
              color:#999;text-transform:uppercase;letter-spacing:.05em">Posted</th>
            <th style="text-align:center;padding:10px 10px;font-size:11px;font-weight:600;
              color:#999;text-transform:uppercase;letter-spacing:.05em">Fit</th>
            <th style="text-align:left;padding:10px 10px;font-size:11px;font-weight:600;
              color:#999;text-transform:uppercase;letter-spacing:.05em">Why</th>
            <th style="padding:10px 10px"></th>
          </tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>

    <div style="padding:16px 32px;background:#fafafa;border-top:1px solid #eee;margin-top:16px">
      <p style="font-size:12px;font-weight:600;color:#bbb;text-transform:uppercase;
        letter-spacing:.05em;margin:0 0 10px">Skipped (score &lt; {MIN_FIT_SCORE})</p>
      <table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse">
        <tbody>{skip_rows}</tbody>
      </table>
    </div>

    <div style="padding:20px 32px;border-top:1px solid #eee">
      <p style="font-size:11px;color:#bbb;margin:0;text-align:center">
        Generated automatically · LinkedIn jobs posted in past 24h · Claude-scored
      </p>
    </div>
  </div>
</body>
</html>"""


# ─── Step 4: Send email ───────────────────────────────────────────────────────

def send_email(html: str, job_count: int):
    print("📧 Sending email...")
    today = datetime.now(timezone.utc).strftime("%b %d")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[Job Digest] {job_count} data analyst roles · {today}"
    msg["From"]    = GMAIL_EMAIL
    msg["To"]      = TO_EMAIL
    msg.attach(MIMEText(html, "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(GMAIL_EMAIL, GMAIL_APP_PASSWORD)
        server.sendmail(GMAIL_EMAIL, TO_EMAIL, msg.as_string())

    print(f"  ✓ Email sent to {TO_EMAIL}")

# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    print(f"\n{'='*60}")
    print(f"  Daily Job Digest — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}\n")

    # 1. Scrape
    run_id     = run_apify_actor()
    dataset_id = wait_for_run(run_id)
    jobs       = fetch_jobs(dataset_id)

    if not jobs:
        print("⚠️  No jobs returned. Exiting.")
        sys.exit(0)

    # 1b. Filter to Canada or Remote before scoring (saves API cost)
    jobs = filter_canada_or_remote(jobs)
    if not jobs:
        print("⚠️  No Canada/Remote jobs found today. Exiting.")
        sys.exit(0)

    # 2. Score
    scored_jobs = score_jobs(jobs)

    # 3. Filter and sort
    qualified = [j for j in scored_jobs if j.get("fit_score", 0) >= MIN_FIT_SCORE]
    qualified.sort(key=lambda j: (-j.get("fit_score", 0), j.get("postedAt", "")))

    print(f"\n📊 Results: {len(qualified)}/{len(scored_jobs)} jobs qualify (score ≥ {MIN_FIT_SCORE})")

    if not qualified:
        print("  No qualifying jobs today. Sending empty digest.")

    # 4. Build + send
    html = build_email_html(qualified, scored_jobs)
    send_email(html, len(qualified))

    print("\n✅ Done!\n")

if __name__ == "__main__":
    main()
