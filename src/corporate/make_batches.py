# -*- coding: utf-8 -*-
"""Turn reviewed corporate email records into per-domain send batches for the existing
mailer, plus a plain-text review file.

    python -m corporate.make_batches \
        --input data/corporate/emails_*.json \
        --batch-no 17 \
        --outdir data/corporate \
        --history data/corporate --history data

Writes, per domain, batch_<no>_corporate_<domain>.csv with exactly the columns
src/send/send_batch.py reads:

    send, name, email, subject, email_body, resume_path, timezone

...plus company / domain / team / contact_title / outreach_status as trailing
informational columns. send_batch.py uses csv.DictReader and only ever touches the
columns it needs, so the extras are inert there and make the CSV readable on its own.

send defaults to "no". Nothing in this pipeline sends until a human edits that column
to "yes". --approve-ready flips only rows whose outreach_status is "ready" (named or
relevant contact, hand-chosen team, real company hook) and is opt-in.

DUPLICATE PROTECTION, in three layers, because the brief asks for no duplicate
companies, contacts or addresses across batches and the existing per-batch sent-log only
covers re-runs of the same batch:

  1. within this run     one row per normalized company AND one per address, across all
                         domains at once. A company in both the Fintech and AI_ML lists
                         is emailed once, in whichever domain it was researched better
                         (ready beats hold beats blocked).
  2. against history     every batch_*.csv and sent_log_*.csv under each --history
                         directory is scanned, and any address already present is
                         dropped. This is what stops batch 17 re-mailing someone from
                         batches 1-16, including the university campaign's own batches.
  3. at send time        send_batch.py's own sent_log_<batch>.csv, unchanged.

A row dropped by layer 1 or 2 is written to the skipped report with its reason - never
silently discarded, because "why is this company missing" is a question you will ask.
"""
import argparse
import csv
import glob
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from corporate.company_db import norm_company, norm_email  # noqa: E402

SEND_COLUMNS = ["send", "name", "email", "subject", "email_body", "resume_path", "timezone"]
INFO_COLUMNS = ["company", "domain", "category", "team_label", "contact_title",
                "outreach_status", "contact_suitability"]
BATCH_COLUMNS = SEND_COLUMNS + INFO_COLUMNS

STATUS_RANK = {"ready": 0, "hold": 1, "blocked": 2}

DOMAIN_SLUG = {"Fintech": "fintech", "Finance": "finance", "AI_ML": "ai_ml"}


def slug(domain: str) -> str:
    return DOMAIN_SLUG.get(domain, domain.lower().replace(" ", "_").replace("/", "_"))


def scan_history(dirs: list) -> set:
    """Every address that appears in any batch CSV or sent-log under `dirs`.

    Reads the `email` column of batch_*.csv and sent_log_*.csv alike - both carry one.
    A missing directory is not an error (a fresh checkout has no history yet); an
    unreadable or malformed file is reported rather than skipped silently, since a
    history file that fails to parse means dedup protection is quietly weaker than it
    looks.
    """
    seen = set()
    problems = []

    for d in dirs:
        base = Path(d)
        if not base.exists():
            continue
        for pattern in ("batch_*.csv", "sent_log_*.csv", "*_batch_*.csv"):
            for path in sorted(base.glob(pattern)):
                try:
                    with open(path, newline="", encoding="utf-8-sig") as f:
                        for row in csv.DictReader(f):
                            if (e := norm_email(row.get("email"))):
                                seen.add(e)
                except (OSError, csv.Error, UnicodeDecodeError) as exc:
                    problems.append(f"{path}: {type(exc).__name__}: {exc}")

    if problems:
        print("WARNING - could not read these history files, dedup is incomplete:")
        for p in problems:
            print(f"  {p}")

    return seen


def dedupe(records: list, history: set) -> tuple:
    """(kept, skipped) where skipped is a list of (record, reason).

    Sorted by status rank first so that when the same company appears twice, the
    better-researched record is the one kept.
    """
    ordered = sorted(
        records,
        key=lambda r: (
            STATUS_RANK.get(r.get("outreach_status"), 9),
            (r.get("company") or "").lower(),
        ),
    )

    kept, skipped = [], []
    seen_company, seen_email = {}, {}

    for r in ordered:
        email = norm_email(r.get("email"))
        company = norm_company(r.get("company"))

        if email and email in history:
            skipped.append((r, f"address {email} already present in an earlier batch or sent-log"))
            continue
        if email and email in seen_email:
            skipped.append((r, f"duplicate address {email}, already used by {seen_email[email]}"))
            continue
        if company and company in seen_company:
            skipped.append((r, f"duplicate company, already covered by {seen_company[company]}"))
            continue

        if company:
            seen_company[company] = f"{r.get('company')} ({r.get('domain')})"
        if email:
            seen_email[email] = f"{r.get('company')} ({r.get('domain')})"
        kept.append(r)

    return kept, skipped


def to_row(r: dict, approve_ready: bool) -> dict:
    ready = r.get("outreach_status") == "ready"
    return {
        "send": "yes" if (approve_ready and ready) else "no",
        "name": r.get("contact_name") or "",
        "email": r.get("email") or "",
        "subject": r.get("subject") or "",
        "email_body": r.get("email_draft") or "",
        "resume_path": r.get("resume_path") or "",
        "timezone": r.get("timezone") or "",
        "company": r.get("company") or "",
        "domain": r.get("domain") or "",
        "category": r.get("category") or "",
        "team_label": r.get("team_label") or "",
        "contact_title": r.get("contact_title") or "",
        "outreach_status": r.get("outreach_status") or "",
        "contact_suitability": r.get("contact_suitability") or "",
    }


def write_review(records: list, path: Path, batch_no: int) -> None:
    """Plain-text review file. The university campaign's hardest-won rule was that every
    batch gets read by a human as text before anything is queued; a spreadsheet cell is
    not how you notice an email reads badly."""
    lines = [f"CORPORATE OUTREACH - BATCH {batch_no} - REVIEW COPY", "=" * 78, ""]

    by_domain = defaultdict(list)
    for r in records:
        by_domain[r.get("domain", "?")].append(r)

    for domain in sorted(by_domain):
        rows = by_domain[domain]
        lines += [f"{'#' * 78}", f"## {domain}  ({len(rows)} companies)", f"{'#' * 78}", ""]
        for i, r in enumerate(rows, 1):
            lines += [
                "-" * 78,
                f"[{domain} {i}/{len(rows)}]  {r.get('company')}  -  {r.get('outreach_status', '?').upper()}",
                f"  website      : {r.get('website', '')}",
                f"  category     : {r.get('category', '')}",
                f"  team         : {r.get('team_label', '')}  (chosen by {r.get('team_selection', '?')})",
                f"  why team     : {r.get('team_reason', '')}",
                f"  contact      : {r.get('contact_name') or '(none)'} - {r.get('contact_title') or ''}",
                f"  email        : {r.get('email') or '(none)'}  [{r.get('email_type') or '?'}]",
                f"  suitability  : {r.get('contact_suitability')} - {r.get('contact_suitability_reason')}",
                f"  source       : {r.get('verification_source', '')}",
                f"  why contact  : {r.get('contact_reason', '')}",
                f"  timezone     : {r.get('timezone') or '(none - cannot send)'}",
                f"  status       : {r.get('outreach_status')} - {r.get('outreach_status_reason')}",
                "",
                f"  SUBJECT: {r.get('subject')}",
                "",
            ]
            lines += ["  " + ln if ln else "" for ln in (r.get("email_draft") or "").split("\n")]
            lines += [""]

    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote review copy -> {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, nargs="+", help="emails JSON file(s) or globs")
    ap.add_argument("--batch-no", type=int, required=True, help="batch number, e.g. 17")
    ap.add_argument("--outdir", required=True, help="where to write the batch CSVs")
    ap.add_argument("--history", action="append", default=[],
                    help="directory of earlier batch/sent-log CSVs to dedup against (repeatable)")
    ap.add_argument("--approve-ready", action="store_true",
                    help="set send=yes for rows whose outreach_status is 'ready' (default: all 'no')")
    ap.add_argument("--include-hold", action="store_true",
                    help="also write 'hold' rows into the batch CSVs (always send=no)")
    args = ap.parse_args()

    records = []
    for pattern in args.input:
        for path in sorted(glob.glob(pattern)) or [pattern]:
            records.extend(json.loads(Path(path).read_text(encoding="utf-8")))

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    history = scan_history(args.history)
    print(f"History: {len(history)} address(es) already contacted in earlier batches.")

    kept, skipped = dedupe(records, history)

    allowed = {"ready"} | ({"hold"} if args.include_hold else set())
    batchable = [r for r in kept if r.get("outreach_status") in allowed]
    for r in kept:
        if r.get("outreach_status") not in allowed:
            skipped.append((r, f"outreach_status={r.get('outreach_status')} not written to a batch"))

    by_domain = defaultdict(list)
    for r in batchable:
        by_domain[r.get("domain", "Other")].append(r)

    for domain, rows in sorted(by_domain.items()):
        out = outdir / f"batch_{args.batch_no}_corporate_{slug(domain)}.csv"
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=BATCH_COLUMNS)
            w.writeheader()
            for r in sorted(rows, key=lambda x: (x.get("company") or "").lower()):
                w.writerow(to_row(r, args.approve_ready))
        n_yes = sum(1 for r in rows if args.approve_ready and r.get("outreach_status") == "ready")
        print(f"Wrote {out}  ({len(rows)} rows, send=yes on {n_yes})")

    write_review(batchable, outdir / f"batch_{args.batch_no}_corporate_review.txt", args.batch_no)

    if skipped:
        report = outdir / f"batch_{args.batch_no}_corporate_skipped.csv"
        with open(report, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["company", "domain", "email", "outreach_status", "skip_reason"])
            for r, reason in skipped:
                w.writerow([r.get("company", ""), r.get("domain", ""), r.get("email") or "",
                            r.get("outreach_status", ""), reason])
        print(f"Wrote {report}  ({len(skipped)} skipped)")

    print(f"\nTotal: {len(records)} generated, {len(batchable)} batched, {len(skipped)} skipped.")
    if not args.approve_ready:
        print("All rows are send=no. Review the .txt / .xlsx, then set send=yes per row "
              "(or re-run with --approve-ready).")


if __name__ == "__main__":
    main()
