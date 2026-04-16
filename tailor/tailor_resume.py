#!/usr/bin/env python3
"""
tailor/tailor_resume.py
-----------------------
Stage 4: Automated resume tailoring.

Reads data/scored_jobs.json, filters to jobs with score >= threshold,
and for each qualifying job calls Claude Opus to tailor the base resume.
Saves results as both .md and .docx in output/resumes/.
Writes a summary to data/tailored_resumes.json for the notifier to use.

Usage:
    python tailor/tailor_resume.py
    python tailor/tailor_resume.py --jobs data/scored_jobs.json --threshold 7
"""

import os
import sys
import json
import re
import time
import logging
import argparse
from datetime import datetime, timezone
from pathlib import Path

import anthropic
from docx import Document
from docx.shared import Pt, Inches, RGBColor, Twips
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
log = logging.getLogger(__name__)

# ─── Config ───────────────────────────────────────────────────────────────────

MODEL = "claude-opus-4-5"
BASE_RESUME_PATH = Path("resumes/base_resume.md")
OUTPUT_DIR = Path("output/resumes")
SUMMARY_PATH = Path("data/tailored_resumes.json")
MIN_RESPONSE_CHARS = 200
INTER_JOB_DELAY = 2  # seconds between API calls when 5+ qualifying jobs

# ─── Helpers ──────────────────────────────────────────────────────────────────


def safe_filename(text: str) -> str:
    """Convert text to a filesystem-safe string."""
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"\s+", "_", text.strip())
    return text[:50]


def get_output_paths(company: str, title: str) -> tuple[Path, Path]:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    stem = f"{today}_{safe_filename(company)}_{safe_filename(title)}"
    return OUTPUT_DIR / f"{stem}.md", OUTPUT_DIR / f"{stem}.docx"


# ─── Claude API call ──────────────────────────────────────────────────────────


def tailor_with_claude(
    client: anthropic.Anthropic, base_resume: str, job: dict
) -> str:
    """Call Claude Opus to tailor the resume for a specific job.
    Retries with exponential backoff on rate limit or transient errors.
    """
    system_prompt = f"""You are an expert resume writer. Your task is to tailor a candidate's resume for a specific job posting.

STRICT RULES — follow all of these exactly:
1. Preserve ALL factual details exactly as written: company names, dates, GPA, degree titles, project names, certifications, school names
2. Do NOT add any skills, technologies, tools, or experiences that are not already in the resume
3. Reorder bullet points within each role to lead with the most relevant ones for this job
4. Adjust bullet point wording to use the job description's terminology where it is truthful and accurate
5. Keep ALL bullet points — less relevant ones may be moved lower but must never be deleted
6. Maintain the exact markdown formatting of the input resume: same ## section headers, same - bullet style, same bold patterns
7. Do not add or remove any sections from the original resume
8. Output must be valid markdown that starts with the # name heading

BASE RESUME:
{base_resume}"""

    user_prompt = f"""Tailor the above resume for the following role:

Job Title: {job.get('title', '')}
Company: {job.get('company', '')}

Job Description:
{(job.get('job_description') or '')[:3000]}

Return only the tailored resume in markdown format. Do not add any preamble or explanation."""

    max_retries = 5
    backoff = 2.0

    for attempt in range(max_retries):
        try:
            message = client.messages.create(
                model=MODEL,
                max_tokens=4096,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
            return message.content[0].text.strip()
        except anthropic.RateLimitError:
            if attempt < max_retries - 1:
                wait = backoff * (2 ** attempt)
                log.warning(f"Rate limited. Retrying in {wait:.0f}s... (attempt {attempt + 1}/{max_retries})")
                time.sleep(wait)
            else:
                raise
        except (anthropic.APIConnectionError, anthropic.InternalServerError) as e:
            if attempt < max_retries - 1:
                wait = backoff * (2 ** attempt)
                log.warning(f"API error ({e}). Retrying in {wait:.0f}s...")
                time.sleep(wait)
            else:
                raise


def validate_response(text: str) -> bool:
    """Return True if the response looks like a valid markdown resume."""
    if len(text) < MIN_RESPONSE_CHARS:
        log.warning(f"Response too short ({len(text)} chars, minimum {MIN_RESPONSE_CHARS})")
        return False
    if not text.lstrip().startswith("#"):
        log.warning("Response does not start with a markdown heading")
        return False
    return True


# ─── DOCX builder ─────────────────────────────────────────────────────────────


def _add_horizontal_rule(paragraph):
    """Add a black bottom border to a paragraph (section rule)."""
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "000000")
    pBdr.append(bottom)
    pPr.append(pBdr)


def _add_right_tab(paragraph, pos_twips: int = 9648):
    """Add a right-aligned tab stop to a paragraph (for role title + date layout)."""
    pPr = paragraph._p.get_or_add_pPr()
    tabs = OxmlElement("w:tabs")
    tab = OxmlElement("w:tab")
    tab.set(qn("w:val"), "right")
    tab.set(qn("w:pos"), str(pos_twips))
    tabs.append(tab)
    pPr.append(tabs)


def _add_hyperlink(paragraph, url: str, display_text: str):
    """Insert a clickable hyperlink run into a paragraph."""
    part = paragraph.part
    r_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)
    run_elem = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "single")
    rPr.append(color)
    rPr.append(u)
    run_elem.append(rPr)
    t = OxmlElement("w:t")
    t.text = display_text
    run_elem.append(t)
    hyperlink.append(run_elem)
    paragraph._p.append(hyperlink)


def _strip_md_bold_italic(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    return text


def md_to_docx(md_text: str, output_path: Path):
    """Convert a tailored markdown resume to a clean black-and-white .docx file.

    Formatting conventions:
    - # Name         → 18 pt bold, centred
    - Contact line   → 10 pt centred, LinkedIn URL hyperlinked
    - ## Section     → 11 pt bold ALL CAPS, black bottom border rule
    - **Role** | Date → 10.5 pt bold role, right-aligned date via tab stop
    - *Company · Loc* → 10 pt italic subtitle
    - - bullet        → List Bullet style
    """
    doc = Document()

    # Page margins
    for section in doc.sections:
        section.top_margin = Inches(0.75)
        section.bottom_margin = Inches(0.75)
        section.left_margin = Inches(0.9)
        section.right_margin = Inches(0.9)

    # Default paragraph style
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor(0, 0, 0)

    lines = md_text.split("\n")
    i = 0
    contact_done = False  # track that we only treat the first non-heading line as contact

    while i < len(lines):
        line = lines[i].rstrip()

        # ── H1: Name ──────────────────────────────────────────────────────────
        if line.startswith("# "):
            name = line[2:].strip()
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(2)
            run = p.add_run(name)
            run.bold = True
            run.font.size = Pt(18)
            run.font.color.rgb = RGBColor(0, 0, 0)
            i += 1
            continue

        # ── Contact line (first non-blank line after H1, contains | or @) ───
        if not contact_done and "|" in line and ("@" in line or "linkedin" in line.lower()):
            contact_done = True
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(8)
            parts = [part.strip() for part in line.split("|")]
            for j, part in enumerate(parts):
                link_match = re.match(r"\[(.+?)\]\((.+?)\)", part)
                if link_match:
                    _add_hyperlink(p, link_match.group(2), link_match.group(1))
                else:
                    p.add_run(part)
                if j < len(parts) - 1:
                    p.add_run("  |  ")
            i += 1
            continue

        # ── H2: Section header ────────────────────────────────────────────────
        if line.startswith("## "):
            section_name = line[3:].strip().upper()
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(3)
            run = p.add_run(section_name)
            run.bold = True
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(0, 0, 0)
            _add_horizontal_rule(p)
            i += 1
            continue

        # ── Bold role line: **Role Title** | Date ──────────────────────────
        bold_pipe = re.match(r"^\*\*(.+?)\*\*\s*\|\s*(.+)$", line)
        if bold_pipe:
            role = bold_pipe.group(1).strip()
            date = _strip_md_bold_italic(bold_pipe.group(2).strip())
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(7)
            p.paragraph_format.space_after = Pt(1)
            _add_right_tab(p)
            r1 = p.add_run(role)
            r1.bold = True
            r1.font.size = Pt(10.5)
            r1.font.color.rgb = RGBColor(0, 0, 0)
            p.add_run("\t")
            r2 = p.add_run(date)
            r2.font.size = Pt(10)
            r2.font.color.rgb = RGBColor(80, 80, 80)
            i += 1
            continue

        # ── Italic subtitle: *Company · Location* ─────────────────────────
        italic_line = re.match(r"^\*([^*].+[^*])\*$", line)
        if italic_line:
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(3)
            run = p.add_run(italic_line.group(1))
            run.italic = True
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor(80, 80, 80)
            i += 1
            continue

        # ── Bullet point ─────────────────────────────────────────────────────
        if line.startswith("- ") or line.startswith("* "):
            content = _strip_md_bold_italic(line[2:].strip())
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.left_indent = Inches(0.25)
            p.paragraph_format.space_after = Pt(2)
            p.add_run(content).font.size = Pt(10)
            i += 1
            continue

        # ── Empty line ────────────────────────────────────────────────────────
        if not line.strip():
            i += 1
            continue

        # ── Fallback: plain paragraph ─────────────────────────────────────────
        clean = _strip_md_bold_italic(line)
        if clean.strip():
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(2)
            p.add_run(clean).font.size = Pt(10)
        i += 1

    doc.save(str(output_path))


# ─── Per-job processing ───────────────────────────────────────────────────────


def process_job(
    client: anthropic.Anthropic,
    base_resume: str,
    job: dict,
    idx: int,
    total: int,
) -> dict:
    company = job.get("company", "Unknown")
    title = job.get("title", "Unknown")
    score = job.get("score", 0)
    log.info(f"[{idx}/{total}] {title} @ {company}  (score {score}/10)")

    md_path, docx_path = get_output_paths(company, title)

    # ── Tailor with Claude ────────────────────────────────────────────────────
    try:
        tailored_md = tailor_with_claude(client, base_resume, job)
        if not validate_response(tailored_md):
            log.warning("  Falling back to base resume (response failed validation)")
            tailored_md = base_resume
    except Exception as e:
        log.warning(f"  Claude API failed ({e}). Falling back to base resume.")
        tailored_md = base_resume

    # ── Save markdown ─────────────────────────────────────────────────────────
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(tailored_md, encoding="utf-8")
    log.info(f"  ✓ {md_path.name}")

    # ── Save docx ─────────────────────────────────────────────────────────────
    docx_result: Path | None = docx_path
    try:
        md_to_docx(tailored_md, docx_path)
        log.info(f"  ✓ {docx_path.name}")
    except Exception as e:
        log.warning(f"  DOCX generation failed ({e}). Skipping .docx for this job.")
        docx_result = None

    return {
        "company": company,
        "title": title,
        "score": score,
        "resume_md_path": str(md_path),
        "resume_docx_path": str(docx_result) if docx_result else None,
    }


# ─── Main ─────────────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(description="Stage 4: Tailor resumes for high-scoring jobs")
    parser.add_argument("--jobs", default=str(SUMMARY_PATH.parent / "scored_jobs.json"))
    parser.add_argument("--threshold", type=int, default=7, help="Minimum fit score (default: 7)")
    parser.add_argument("--base-resume", default=str(BASE_RESUME_PATH))
    parser.add_argument("--output-dir", default=str(OUTPUT_DIR))
    args = parser.parse_args()

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        log.error("ANTHROPIC_API_KEY environment variable is not set.")
        sys.exit(1)

    # Load base resume
    base_resume_path = Path(args.base_resume)
    if not base_resume_path.exists():
        log.error(f"Base resume not found: {base_resume_path}")
        sys.exit(1)
    base_resume = base_resume_path.read_text(encoding="utf-8")

    # Load scored jobs
    jobs_path = Path(args.jobs)
    if not jobs_path.exists():
        log.error(f"Scored jobs file not found: {jobs_path}. Run scorer first.")
        sys.exit(1)
    all_jobs = json.loads(jobs_path.read_text(encoding="utf-8"))

    # Filter by threshold
    qualifying = [j for j in all_jobs if j.get("score", 0) >= args.threshold]

    print(f"\n{'='*60}")
    print(f"  Stage 4: Tailor — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}")
    print(f"  {len(qualifying)}/{len(all_jobs)} jobs qualify (score ≥ {args.threshold})\n")

    if not qualifying:
        log.info("No qualifying jobs to tailor.")
        SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
        SUMMARY_PATH.write_text("[]", encoding="utf-8")
        sys.exit(0)

    OUTPUT_DIR_PATH = Path(args.output_dir)
    OUTPUT_DIR_PATH.mkdir(parents=True, exist_ok=True)

    client = anthropic.Anthropic(api_key=api_key)
    summaries = []

    for idx, job in enumerate(qualifying, 1):
        result = process_job(client, base_resume, job, idx, len(qualifying))
        summaries.append(result)
        # Throttle when 5+ jobs to avoid rate limits
        if len(qualifying) >= 5 and idx < len(qualifying):
            time.sleep(INTER_JOB_DELAY)

    # Save summary for the notifier
    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_PATH.write_text(json.dumps(summaries, indent=2), encoding="utf-8")

    print(f"\n{'='*60}")
    print(f"  {len(summaries)} resume(s) generated → {OUTPUT_DIR_PATH}")
    print(f"  Summary → {SUMMARY_PATH}")
    print(f"{'='*60}")
    for s in summaries:
        print(f"  [{s['score']}/10] {s['title']} @ {s['company']}")
        print(f"         .md  : {s['resume_md_path']}")
        if s["resume_docx_path"]:
            print(f"         .docx: {s['resume_docx_path']}")
    print()


if __name__ == "__main__":
    main()
