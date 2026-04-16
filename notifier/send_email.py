#!/usr/bin/env python3
"""
notifier/send_email.py
----------------------
Stage 3 (+ Stage 4 integration): Build and send the daily job digest email.
Reads data/scored_jobs.json for job results and optionally
data/tailored_resumes.json to annotate jobs with tailored resume filenames.

Usage:
    python notifier/send_email.py
    python notifier/send_email.py --jobs data/scored_jobs.json --tailored data/tailored_resumes.json
"""

import os
import sys
import json
import smtplib
import argparse
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

GMAIL_EMAIL = os.environ["GMAIL_EMAIL"]
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]
TO_EMAIL = os.environ.get("TO_EMAIL", GMAIL_EMAIL)

JOBS_PATH = Path("data/scored_jobs.json")
TAILORED_PATH = Path("data/tailored_resumes.json")
MIN_FIT_SCORE = 6


def build_email_html(
    qualified: list[dict],
    all_jobs: list[dict],
    tailored_map: dict[str, dict],
) -> str:
    today = datetime.now(timezone.utc).strftime("%B %d, %Y")
    skipped = [j for j in all_jobs if j.get("score", 0) < MIN_FIT_SCORE]

    rows = ""
    for j in qualified:
        stretch_flag = " ⚠️" if j.get("seniority_stretch") else ""
        score = j["score"]
        score_color = "#2d7a4f" if score >= 8 else "#8a5d00" if score >= 6 else "#a32d2d"
        link = j.get("link", "#")
        region = j.get("_region", "")
        region_color = "#1a5c2a" if "Canada" in region else "#1a3a5c"

        # Tailored resume note
        job_key = f"{j.get('company', '')}|{j.get('title', '')}"
        tailored = tailored_map.get(job_key)
        tailored_note = ""
        if tailored:
            fname = Path(tailored.get("resume_docx_path") or tailored.get("resume_md_path", "")).name
            tailored_note = f"""
          <div style="margin-top:5px;font-size:11px;color:#2d7a4f">
            ✅ Tailored resume generated: {fname}
          </div>"""

        rows += f"""
        <tr>
          <td style="padding:12px 10px;border-bottom:1px solid #eee">
            <strong style="font-size:14px">{j.get('title', '')}{stretch_flag}</strong><br>
            <span style="color:#666;font-size:13px">{j.get('company', '')} · {j.get('location', '')}</span><br>
            <span style="background:{region_color}18;color:{region_color};font-size:11px;font-weight:600;
              padding:2px 7px;border-radius:10px;display:inline-block;margin-top:3px">{region}</span>
            {tailored_note}
          </td>
          <td style="padding:12px 10px;border-bottom:1px solid #eee;white-space:nowrap;font-size:13px;color:#888">
            {(j.get('postedAt') or '')[:10]}
          </td>
          <td style="padding:12px 10px;border-bottom:1px solid #eee;text-align:center">
            <span style="background:{score_color}18;color:{score_color};font-weight:600;font-size:13px;
              padding:3px 10px;border-radius:20px;white-space:nowrap">{score}/10</span>
          </td>
          <td style="padding:12px 10px;border-bottom:1px solid #eee;font-size:12px;color:#555;max-width:180px">
            {j.get('reasoning', '')}
          </td>
          <td style="padding:12px 10px;border-bottom:1px solid #eee">
            <a href="{link}" style="background:#1a1a2e;color:#fff;font-size:12px;font-weight:600;
              padding:5px 12px;border-radius:6px;text-decoration:none">Apply ↗</a>
          </td>
        </tr>"""

    skip_rows = ""
    for j in skipped[:8]:
        skip_rows += f"""
        <tr>
          <td style="padding:8px 10px;border-bottom:1px solid #f5f5f5;font-size:13px">
            {j.get('title', '')} — {j.get('company', '')}
          </td>
          <td style="padding:8px 10px;border-bottom:1px solid #f5f5f5;font-size:12px;color:#999">
            Score {j.get('score', 0)}/10 · {j.get('reasoning', '')}
          </td>
        </tr>"""

    tailored_count = len(tailored_map)
    tailored_note_header = (
        f" · {tailored_count} resume(s) auto-tailored"
        if tailored_count > 0
        else ""
    )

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
        {len(qualified)} shortlisted of {len(all_jobs)} Canada/Remote · fit score ≥ {MIN_FIT_SCORE}/10{tailored_note_header}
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


def send_email(html: str, job_count: int):
    print("📧 Sending email...")
    today = datetime.now(timezone.utc).strftime("%b %d")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[Job Digest] {job_count} data analyst roles · {today}"
    msg["From"] = GMAIL_EMAIL
    msg["To"] = TO_EMAIL
    msg.attach(MIMEText(html, "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(GMAIL_EMAIL, GMAIL_APP_PASSWORD)
        server.sendmail(GMAIL_EMAIL, TO_EMAIL, msg.as_string())

    print(f"  ✓ Email sent to {TO_EMAIL}")


def main():
    parser = argparse.ArgumentParser(description="Stage 3: Send job digest email")
    parser.add_argument("--jobs", default=str(JOBS_PATH))
    parser.add_argument("--tailored", default=str(TAILORED_PATH))
    args = parser.parse_args()

    jobs_path = Path(args.jobs)
    if not jobs_path.exists():
        print(f"⚠️  {jobs_path} not found. Run scorer first.")
        sys.exit(1)

    all_jobs = json.loads(jobs_path.read_text(encoding="utf-8"))

    # Load tailored resume summary if it exists
    tailored_map: dict[str, dict] = {}
    tailored_path = Path(args.tailored)
    if tailored_path.exists():
        summaries = json.loads(tailored_path.read_text(encoding="utf-8"))
        for s in summaries:
            key = f"{s.get('company', '')}|{s.get('title', '')}"
            tailored_map[key] = s
        print(f"  Loaded {len(tailored_map)} tailored resume(s)")

    qualified = [j for j in all_jobs if j.get("score", 0) >= MIN_FIT_SCORE]
    qualified.sort(key=lambda j: -j.get("score", 0))

    print(f"\n{'='*60}")
    print(f"  Stage 3: Notify — {len(qualified)}/{len(all_jobs)} jobs qualify")
    print(f"{'='*60}\n")

    if not qualified:
        print("  No qualifying jobs today. Sending empty digest.")

    html = build_email_html(qualified, all_jobs, tailored_map)
    send_email(html, len(qualified))
    print("\n✅ Done!\n")


if __name__ == "__main__":
    main()
