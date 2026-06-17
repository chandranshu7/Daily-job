#!/usr/bin/env python3
"""
scraper/apify_scraper.py
------------------------
Stage 1: Scrape LinkedIn jobs via Apify, apply Canada/Remote filter,
and save raw results to data/raw_jobs.json.

Usage:
    python scraper/apify_scraper.py
"""

import os
import sys
import time
import json
import requests
from datetime import datetime, timezone
from pathlib import Path

APIFY_TOKEN = os.environ["APIFY_TOKEN"]

ACTOR_ID = "curious_coder~linkedin-jobs-scraper"
LINKEDIN_URL = (
    "https://www.linkedin.com/jobs/search/"
    "?keywords=data%20analyst"
    "&location=Canada"
    "&f_TPR=r86400"  # past 24 hours
    "&position=1&pageNum=0"
)
JOB_COUNT = 50
OUTPUT_PATH = Path("data/raw_jobs.json")

CANADA_KEYWORDS = {
    "canada", "ontario", "british columbia", "alberta", "quebec", "manitoba",
    "saskatchewan", "nova scotia", "new brunswick", "bc",
    "toronto", "vancouver", "montreal", "ottawa", "calgary", "edmonton",
    "winnipeg", "halifax", "waterloo", "kitchener", "mississauga", "brampton",
}


def run_apify_actor() -> str:
    print("▶ Starting Apify LinkedIn scraper...")
    run_resp = requests.post(
        f"https://api.apify.com/v2/acts/{ACTOR_ID}/runs?token={APIFY_TOKEN}",
        json={"urls": [LINKEDIN_URL], "count": JOB_COUNT, "scrapeCompany": False},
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
    print(f"  Retrieved {len(jobs)} jobs from Apify")
    return jobs


def _job_region(job: dict) -> str:
    location = (job.get("location") or "").lower()
    title = (job.get("title") or "").lower()
    desc = (job.get("descriptionText") or "").lower()[:300]
    if any(kw in location for kw in CANADA_KEYWORDS):
        return "🍁 Canada"
    if "remote" in location or "remote" in title or "work from home" in desc:
        return "🌐 Remote"
    return ""


def filter_canada_or_remote(jobs: list[dict]) -> list[dict]:
    kept, dropped = [], []
    for j in jobs:
        region = _job_region(j)
        if region:
            j["_region"] = region
            kept.append(j)
        else:
            # Log first few dropped so we can diagnose filter issues in Actions logs
            if len(dropped) < 5:
                print(f"  ✗ Dropped: {j.get('title','?')} @ {j.get('location','?')}")
            dropped.append(j)
    print(f"  Location filter: kept {len(kept)}, dropped {len(dropped)}")
    return kept


def main():
    print(f"\n{'='*60}")
    print(f"  Stage 1: Scrape — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}\n")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    run_id = run_apify_actor()
    dataset_id = wait_for_run(run_id)
    jobs = fetch_jobs(dataset_id)

    if not jobs:
        print("⚠️  Apify returned 0 jobs. Writing empty file and continuing.")
        OUTPUT_PATH.write_text("[]", encoding="utf-8")
        sys.exit(0)

    jobs = filter_canada_or_remote(jobs)

    # Always write the file — even if empty — so downstream stages don't fail
    OUTPUT_PATH.write_text(json.dumps(jobs, indent=2), encoding="utf-8")

    if not jobs:
        print("⚠️  0 jobs passed Canada/Remote filter. Wrote empty file.")
    else:
        print(f"\n✅ Saved {len(jobs)} jobs → {OUTPUT_PATH}\n")


if __name__ == "__main__":
    main()
