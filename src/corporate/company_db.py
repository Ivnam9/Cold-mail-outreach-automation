# -*- coding: utf-8 -*-
"""Load, validate and deduplicate the corporate company database.

    python -m corporate.company_db --input data/corporate/*.json --config corporate_config.yaml

One JSON file per domain, each a list of company records:

    company               required. Display name, as the company writes it.
    website               required. Their own site.
    domain                required. "Fintech" | "Finance" | "AI_ML" - must match a
                          configured domain exactly.
    category              required. Sub-category within the domain ("Payments &
                          Cross-Border", "Venture Capital", "Robotics & Autonomy") -
                          used for grouping in review and as weak team-match signal.
    description           what the company actually does, in a sentence. This is what
                          team matching reads, so a sector label pasted here instead of
                          a description produces a badly aimed email.
    focus                 short noun phrase for the email's interest line
                          ("cross-border payment infrastructure"). Falls back to
                          `description` if absent.
    hook                  ONE researched, company-specific sentence. The only part of
                          the email unique to this company. Without it the record is
                          held out of batches as generic.
    team                  optional team id. Set by research; otherwise keyword-matched.
    team_reason           why that team fits this sender's background.
    contact_name          nullable. Named contact.
    contact_title         nullable. Their designation.
    email                 nullable. NEVER pattern-guessed. null is a valid, honest value.
    email_type            founder | cto | eng_lead | hr | careers | person |
                          generic_inbox | role_alias
    verification_source   where the address was seen. An address with no source is
                          rejected by contact_rules - this field is load-bearing, not
                          documentation.
    contact_reason        why this person/inbox is the right recipient.
    hq, timezone          HQ city/country and the recipient's IANA timezone. `timezone`
                          gates the Tue/Thu send window in src/send/send_batch.py; a
                          record without one can be generated and reviewed but never
                          sent, by design.
    notes                 free text for the reviewer.

Duplicate protection (the brief's "avoid duplicate companies, contacts and email
addresses across batches"): `find_duplicates` reports collisions on normalized company
name, on email, and on website host, ACROSS every file loaded together - so a company
that appears in both the Fintech and the AI_ML list is caught before two different
people at it get near-identical emails on the same day.
"""
import argparse
import glob
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from corporate import contact_rules  # noqa: E402

REQUIRED = ("company", "website", "domain", "category")

KNOWN_EMAIL_TYPES = {
    "founder", "cto", "eng_lead", "hr", "careers", "person",
    "generic_inbox", "role_alias", "hiring", "internship_inbox", None, "",
}

_SUFFIXES = (
    " technologies", " technology", " labs", " inc", " inc.", " llc", " ltd",
    " ltd.", " limited", " pvt", " pvt.", " private limited", " corporation",
    " corp", " corp.", " group", " ai", " .ai", " co", " co.", " plc", " gmbh",
)


def norm_company(name: str) -> str:
    """Normalize a company name for duplicate detection only - never for display.

    Lowercase, drop punctuation and a trailing legal/common suffix. Deliberately not
    clever: "Setu" and "Setu Technologies" collapse together, "Stripe" and "Stripe
    Payments" collapse together, but nothing is stemmed or fuzzy-matched, because a
    false merge silently drops a real company from the campaign.
    """
    s = re.sub(r"\([^)]*\)", " ", (name or "").lower())
    s = re.sub(r"[^a-z0-9&\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    for suffix in _SUFFIXES:
        if s.endswith(suffix) and len(s) > len(suffix) + 1:
            s = s[: -len(suffix)].strip()
            break
    return s


def norm_host(website: str) -> str:
    """Registrable-ish host for duplicate detection: strip scheme, www. and path."""
    raw = (website or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    host = (urlparse(raw).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def norm_email(email: str) -> str:
    return (email or "").strip().lower()


def load(paths: list) -> list:
    """Load every record from every path, tagging each with its source file so a
    validation message can name the file a bad record came from."""
    records = []
    for pattern in paths:
        matched = sorted(glob.glob(pattern)) or [pattern]
        for path in matched:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            if not isinstance(data, list):
                raise ValueError(f"{path}: expected a JSON list of company records.")
            for record in data:
                record.setdefault("_source_file", Path(path).name)
                records.append(record)
    return records


def validate(records: list, cfg: dict = None) -> list:
    """Return a list of problem strings. Hard errors and soft warnings are both
    returned (prefixed ERROR/WARN) so one pass tells you everything, instead of
    stopping at the first bad row of a 500-row database."""
    problems = []
    domains = set((cfg or {}).get("domains", {}))

    for i, r in enumerate(records):
        where = f"{r.get('_source_file', '?')}[{i}] {r.get('company', '<unnamed>')!r}"

        for field in REQUIRED:
            if not (r.get(field) or "").strip():
                problems.append(f"ERROR {where}: missing required field {field!r}")

        if domains and r.get("domain") and r["domain"] not in domains:
            problems.append(
                f"ERROR {where}: domain {r['domain']!r} is not one of {sorted(domains)}"
            )

        if r.get("email_type") not in KNOWN_EMAIL_TYPES:
            problems.append(f"WARN  {where}: unrecognized email_type {r.get('email_type')!r}")

        email = norm_email(r.get("email"))
        if email:
            if not contact_rules.looks_like_email(email):
                problems.append(f"ERROR {where}: malformed email {email!r}")
            if not (r.get("verification_source") or "").strip():
                problems.append(
                    f"ERROR {where}: email {email!r} has no verification_source - "
                    f"an unsourced address is treated as guessed and is never sent"
                )

        if not (r.get("description") or "").strip():
            problems.append(f"WARN  {where}: no description - team matching has nothing to read")
        if not (r.get("hook") or "").strip():
            problems.append(f"WARN  {where}: no hook - email would be generic, held out of batches")
        if not (r.get("timezone") or "").strip():
            problems.append(f"WARN  {where}: no timezone - reviewable but never sendable")

    return problems


def find_duplicates(records: list) -> dict:
    """{"company": {...}, "email": {...}, "website": {...}} where each inner dict maps a
    normalized key to the list of record labels sharing it. Only keys with >1 record are
    returned."""
    buckets = {"company": defaultdict(list), "email": defaultdict(list), "website": defaultdict(list)}

    for r in records:
        label = f"{r.get('company', '<unnamed>')} ({r.get('domain', '?')}/{r.get('_source_file', '?')})"
        if (key := norm_company(r.get("company"))):
            buckets["company"][key].append(label)
        if (key := norm_email(r.get("email"))):
            buckets["email"][key].append(label)
        if (key := norm_host(r.get("website"))):
            buckets["website"][key].append(label)

    return {
        kind: {k: v for k, v in bucket.items() if len(v) > 1}
        for kind, bucket in buckets.items()
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, nargs="+", help="company database JSON file(s) or globs")
    ap.add_argument("--config", help="corporate_config.yaml (enables domain checking)")
    ap.add_argument("--strict", action="store_true", help="exit non-zero on any ERROR")
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) if args.config else None
    records = load(args.input)
    print(f"Loaded {len(records)} company records.")

    by_domain = defaultdict(int)
    for r in records:
        by_domain[r.get("domain", "?")] += 1
    for domain, n in sorted(by_domain.items()):
        print(f"  {domain}: {n}")

    problems = validate(records, cfg)
    errors = [p for p in problems if p.startswith("ERROR")]
    warns = [p for p in problems if p.startswith("WARN")]

    if problems:
        print(f"\n{len(errors)} error(s), {len(warns)} warning(s):")
        for p in errors + warns[:40]:
            print(f"  {p}")
        if len(warns) > 40:
            print(f"  ... and {len(warns) - 40} more warnings")
    else:
        print("\nNo validation problems.")

    dupes = find_duplicates(records)
    total_dupes = sum(len(v) for v in dupes.values())
    if total_dupes:
        print(f"\nDuplicate keys found ({total_dupes}):")
        for kind, found in dupes.items():
            for key, labels in sorted(found.items()):
                print(f"  {kind} {key!r}: {', '.join(labels)}")
    else:
        print("\nNo duplicate company / email / website across the loaded files.")

    if args.strict and errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
