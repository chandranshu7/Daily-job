#!/usr/bin/env python3
"""
scorer/score_jobs.py
--------------------
Stage 2: Score scraped jobs against the candidate's resume using Claude,
and save results to data/scored_jobs.json.

Usage:
    python scorer/score_jobs.py
    python scorer/score_jobs.py --input data/raw_jobs.json --output data/scored_jobs.json
"""

import os
import sys
import time
import json
import argparse
from pathlib import Path
import anthropic

ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
INPUT_PATH = Path("data/raw_jobs.json")
OUTPUT_PATH = Path("data/scored_jobs.json")
BATCH_SIZE = 5
MODEL = "claude-sonnet-4-6"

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
    - Built REST APIs, queried datasets with Python and SQL
    - Developed real-time data pipelines using WebSockets

  Jio Platforms Limited — Data Analyst Intern (Apr 2022 – Jun 2023)
    - Analyzed 100K+ records, conducted EDA with Python/SQL/Excel
    - Designed 4+ Tableau dashboards, improved reporting accuracy ~25%

Projects: Canada Brief (FastAPI/PostgreSQL), RealOrFake Detector, MarketPulse AI (Streamlit)
Certifications: Google Advanced Data Analytics Professional, Data Science Specialization
Total relevant experience: ~2 years
"""


def score_batch(client: anthropic.Anthropic, jobs: list[dict], global_offset: int) -> list[dict]:
    jobs_block = ""
    for i, j in enumerate(jobs):
        desc = (j.get("descriptionText") or "")[:800]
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
  - "job_index": integer (0-based)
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
        model=MODEL,
        max_tokens=600,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()

    batch_scores = json.loads(raw)
    for s in batch_scores:
        s["job_index"] = s["job_index"] + global_offset
    return batch_scores


def score_jobs(jobs: list[dict]) -> list[dict]:
    print("🤖 Scoring jobs with Claude API (batches of 5)...")
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    all_scores = []
    for batch_start in range(0, len(jobs), BATCH_SIZE):
        batch = jobs[batch_start: batch_start + BATCH_SIZE]
        batch_num = batch_start // BATCH_SIZE + 1
        total_batches = (len(jobs) + BATCH_SIZE - 1) // BATCH_SIZE
        print(f"  Batch {batch_num}/{total_batches}...")

        try:
            scores = score_batch(client, batch, batch_start)
            all_scores.extend(scores)
        except (json.JSONDecodeError, Exception) as e:
            err = f"{type(e).__name__}: {str(e)[:120]}"
            print(f"  ⚠️  Batch {batch_num} failed — {err}")
            for i in range(len(batch)):
                all_scores.append({
                    "job_index": batch_start + i,
                    "score": 0,
                    "seniority_stretch": False,
                    "reason": f"ERR: {err[:80]}",
                })
        time.sleep(1)

    score_map = {s["job_index"]: s for s in all_scores}
    enriched = []
    for i, job in enumerate(jobs):
        s = score_map.get(i, {})
        enriched.append({
            "title": job.get("title", ""),
            "company": job.get("companyName", ""),
            "location": job.get("location", ""),
            "link": job.get("link", ""),
            "postedAt": job.get("postedAt", ""),
            "_region": job.get("_region", ""),
            "score": s.get("score", 0),
            "seniority_stretch": s.get("seniority_stretch", False),
            "reasoning": s.get("reason", ""),
            "job_description": job.get("descriptionText", ""),
        })

    print(f"  ✓ Scored {len(enriched)} jobs")
    return enriched


def main():
    parser = argparse.ArgumentParser(description="Stage 2: Score jobs with Claude")
    parser.add_argument("--input", default=str(INPUT_PATH))
    parser.add_argument("--output", default=str(OUTPUT_PATH))
    args = parser.parse_args()

    jobs_path = Path(args.input)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    if not jobs_path.exists():
        print(f"⚠️  {jobs_path} not found — writing empty scored file.")
        out.write_text("[]", encoding="utf-8")
        sys.exit(0)

    jobs = json.loads(jobs_path.read_text(encoding="utf-8"))

    print(f"\n{'='*60}")
    print(f"  Stage 2: Score — {len(jobs)} jobs loaded")
    print(f"{'='*60}\n")

    if not jobs:
        print("⚠️  0 jobs to score. Writing empty scored file.")
        out.write_text("[]", encoding="utf-8")
        sys.exit(0)

    scored = score_jobs(jobs)
    scored.sort(key=lambda j: -j.get("score", 0))

    out.write_text(json.dumps(scored, indent=2), encoding="utf-8")

    qualified = [j for j in scored if j.get("score", 0) >= 6]
    print(f"\n✅ {len(qualified)}/{len(scored)} jobs scored ≥ 6 → {out}\n")


if __name__ == "__main__":
    main()
