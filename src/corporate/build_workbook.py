# -*- coding: utf-8 -*-
"""Corporate review workbook - one sheet per domain, every field the brief asks to be
stored, for human review before a single email is approved.

    python -m corporate.build_workbook --input data/corporate/emails_*.json \
        --output Corporate_Outreach_Batch17.xlsx

Separate from src/export/build_workbook.py (which keeps the university campaign's
columns) but imports its header fill, font and wrap styling, so both workbooks look
like the same tool produced them.

Column order is chosen for review speed, not for symmetry with the stored schema:
Status and Suitability come before the email body, because the first pass over this
sheet is "which rows am I even considering", and the second is "is this email good".
Rows are sorted ready -> hold -> blocked, then by company.
"""
import argparse
import glob
import json
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from export.build_workbook import HEADER_FILL, HEADER_FONT, WRAP  # noqa: E402

# (header, record key, column width)
COLUMNS = [
    ("Status", "outreach_status", 12),
    ("Status Reason", "outreach_status_reason", 34),
    ("Company", "company", 24),
    ("Website", "website", 30),
    ("Domain", "domain", 10),
    ("Category", "category", 26),
    ("Relevant Team", "team_label", 26),
    ("Team Chosen By", "team_selection", 14),
    ("Why This Team", "team_reason", 44),
    ("Contact Name", "contact_name", 22),
    ("Designation", "contact_title", 26),
    ("Email", "email", 30),
    ("Email Type", "email_type", 14),
    ("Suitability", "contact_suitability", 15),
    ("Suitability Reason", "contact_suitability_reason", 40),
    ("Verification Status", "verification_status", 18),
    ("Verification Source", "verification_source", 42),
    ("Why This Contact", "contact_reason", 40),
    ("What They Do", "description", 56),
    ("Company Hook", "hook", 50),
    ("Subject", "subject", 52),
    ("Personalized Email", "email_draft", 110),
    ("Resume Attachment", "resume_path", 34),
    ("HQ", "hq", 22),
    ("Timezone", "timezone", 20),
    ("Notes", "notes", 34),
]

STATUS_ORDER = {"ready": 0, "hold": 1, "blocked": 2}

STATUS_FILL = {
    "ready": PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid"),
    "hold": PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid"),
    "blocked": PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid"),
}


def build(records: list, out_path: str) -> None:
    groups = defaultdict(list)
    for r in records:
        groups[r.get("domain_bucket") or r.get("domain") or "Other"].append(r)

    wb = Workbook()
    wb.remove(wb.active)

    for domain in sorted(groups, key=lambda d: -len(groups[d])):
        rows = sorted(
            groups[domain],
            key=lambda r: (
                STATUS_ORDER.get(r.get("outreach_status"), 9),
                (r.get("company") or "").lower(),
            ),
        )

        ws = wb.create_sheet(title=domain[:31])
        ws.append([header for header, _, _ in COLUMNS])

        for cell in ws[1]:
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = WRAP

        for r in rows:
            ws.append([
                "" if r.get(key) is None else str(r.get(key, ""))
                for _, key, _ in COLUMNS
            ])

        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = WRAP
            status = (row[0].value or "").strip()
            if status in STATUS_FILL:
                row[0].fill = STATUS_FILL[status]
                row[0].font = Font(bold=True)

        for idx, (_, _, width) in enumerate(COLUMNS, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width

        ws.freeze_panes = "C2"
        ws.auto_filter.ref = ws.dimensions

    wb.save(out_path)

    print(f"Saved {out_path} ({len(records)} companies across {len(groups)} sheets)")
    for domain in sorted(groups, key=lambda d: -len(groups[d])):
        counts = defaultdict(int)
        for r in groups[domain]:
            counts[r.get("outreach_status", "?")] += 1
        detail = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        print(f"  {domain}: {len(groups[domain])} ({detail})")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, nargs="+", help="emails JSON file(s) or globs")
    ap.add_argument("--output", required=True, help="output .xlsx path")
    args = ap.parse_args()

    records = []
    for pattern in args.input:
        for path in sorted(glob.glob(pattern)) or [pattern]:
            records.extend(json.loads(Path(path).read_text(encoding="utf-8")))

    build(records, args.output)


if __name__ == "__main__":
    main()
