# -*- coding: utf-8 -*-
"""Generate a corporate internship email + subject line per company record.

    python -m corporate.email_generator \
        --input data/corporate/companies_fintech.json \
        --config corporate_config.yaml \
        --output data/corporate/emails_fintech.json

Input: a JSON list of company records (see company_db.py for the schema and what each
field is for). Output: the same records plus

    domain_bucket        == domain, so src/export/ and the review workbook can group
    team_id, team_label, team_selection
    subject              "Internship Opportunities | {team_label} | Example Institute"
    email_draft          the full body including the signature
    resume_path          the one common resume (same for all three domains)
    contact_suitability  / contact_suitability_reason   (contact_rules.classify)
    outreach_status      "ready" | "hold" | "blocked" - see status_for() below

Deliberately NOT a third mode inside src/generate/email_generator.py. That file is the
university campaign's generator, it is covered by tests asserting byte-identical output,
and the corporate body has a different shape (team-targeted opening, immediate
availability, role flexibility, LinkedIn). Bolting a third branch onto every function in
it would put the working campaign at risk to save one file.

The two generators share the config-driven approach, the salutation handling and the
"never fabricate" discipline, and nothing else.

Body shape, in order, per the brief:
    salutation
    intro          who the sender is
    interest       why THIS company - config `interest` line + the record's own `hook`
    fit            the chosen team + that team's `angle` + 2-3 project bullets
    credential     domain-specific extra (CFA for Finance, incoming role)
    ask            would you take an intern + available immediately + open to another role
    closing        resume attached, LinkedIn, signature
"""
import argparse
import glob
import json
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from corporate import contact_rules  # noqa: E402
from corporate.team_matcher import select_team  # noqa: E402

TITLE_PREFIXES = ("Dr.", "Dr", "Prof.", "Prof", "Sir", "Dame", "Mr.", "Ms.", "Mrs.")

READY = "ready"
HOLD = "hold"
BLOCKED = "blocked"


def _squash(text: str) -> str:
    """Collapse the newlines a YAML folded block (">") leaves behind into single
    spaces, so a config value wrapped across lines for readability renders as one
    paragraph."""
    return re.sub(r"\s+", " ", (text or "").strip())


def salutation(contact_name: str) -> str:
    """"Dear <name>," for a named contact, "Dear Team," for a hiring inbox with nobody
    attached to it.

    Never "Dear Prof." - that is the university generator's default and would be absurd
    addressed to a CTO. Any title the name already carries is kept. A parenthetical
    disambiguator from the source list ("Sawan Rauniyar (Co-Founder and CTO)") is
    stripped from the greeting but stays in the record's Contact Name column.
    """
    clean = re.sub(r"\s*\([^)]*\)\s*", " ", (contact_name or "")).strip()
    clean = re.sub(r"\s+", " ", clean)

    if not clean:
        return "Dear Team,"

    # A single mononym ("Aman", "Priyesh") is how several source records name a
    # founder; "Dear Aman," is correct and natural, so no honorific is added.
    return f"Dear {clean},"


def possessive(name: str) -> str:
    """\"Stripe's\", but \"Estee Advisors'\" for a name that already ends in s.

    Worth a function because the alternative is an email whose second sentence says
    \"Estee Advisors's work\" to a quant fund - a small error, in the most conspicuous
    position in the paragraph. Names ending in an s-like sound (s, x, z) take the bare
    apostrophe; everything else takes 's.
    """
    clean = (name or "").strip()
    if not clean:
        return clean
    return clean + ("'" if clean[-1].lower() in "sxz" else "'s")


def build_subject(team_label: str, institution_short: str) -> str:
    """"Internship Opportunities | {team} | Example Institute" - the team is the specific part,
    which is the whole point of the subject line. A subject that says only
    "Internship Opportunity | Example Institute" is indistinguishable from every other
    student's email in that inbox."""
    return f"Internship Opportunities | {team_label} | {institution_short}"


def project_bullets(team: dict, cfg: dict, limit: int = 2) -> list:
    """The team's `pitch` list, resolved to project sentences, most relevant first.
    Raises on an unknown project id rather than silently dropping it - a pitch that
    quietly loses its strongest project is the kind of failure nobody notices."""
    projects = cfg["projects"]
    out = []
    for pid in (team.get("pitch") or [])[:limit]:
        if pid not in projects:
            raise ValueError(
                f"Team {team['id']!r} pitches unknown project {pid!r}; "
                f"config defines {sorted(projects)}."
            )
        out.append(_squash(projects[pid]["bullet"]))
    if not out:
        raise ValueError(f"Team {team['id']!r} has an empty 'pitch' list.")
    return out


def build_body(company: dict, team: dict, cfg: dict) -> str:
    s = cfg["sender"]
    sig = cfg["signature"]
    tpl = cfg["templates"]

    intro = _squash(tpl["intro"]).format(
        name=s["name"],
        year=s["year"],
        degree=s["degree"],
        institution=s["institution"],
        minors=s["minors"],
    )

    interest = _squash(tpl["interest"]).format(
        company=company["company"],
        company_possessive=possessive(company["company"]),
        focus=_squash(company.get("focus") or company.get("description") or "").rstrip("."),
        team_label=team["label"],
    )

    # The record's own researched sentence. This is the only part of the email that is
    # unique to this company, so a record without one is a record that has not been
    # researched - company_db.validate() warns, and the paragraph just omits it rather
    # than inventing a claim about the company.
    hook = _squash(company.get("hook") or "")
    interest_para = f"{interest} {hook}".strip() if hook else interest

    bullets = project_bullets(team, cfg)
    angle = _squash(team.get("angle") or "")

    fit_lead = (
        f"I am writing to you about the {team['label']} team in particular, "
        f"where I think my background would be most useful."
    )
    # One paragraph, not two: the team claim and the evidence for it belong together.
    fit_para = " ".join(x for x in ([fit_lead, angle] + bullets) if x)

    credential_keys = (cfg["domains"][company["domain"]].get("credentials") or [])
    available = s.get("credentials", {})
    credential_para = " ".join(
        _squash(available[k]) for k in credential_keys if available.get(k)
    )

    ask = _squash(tpl["ask"]).format(
        company=company["company"],
        team_label=team["label"],
    )

    closing = tpl["closing"].format(
        name=s["name"],
        degree=s["degree"],
        institution=s["institution"],
        minor_line=sig["minor_line"],
        institution_short=sig["institution_short"],
        institution_email=sig["institution_email"],
        personal_email=sig["personal_email"],
        phone=sig["phone"],
        linkedin=sig["linkedin"],
    ).strip()

    paragraphs = [
        salutation(company.get("contact_name")),
        f"I hope you are doing well. {intro}",
        interest_para,
        fit_para,
    ]
    if credential_para:
        paragraphs.append(credential_para)
    paragraphs += [ask, closing]

    body = "\n\n".join(p for p in paragraphs if p)

    # Same guard as the university generator: em/en dashes survive SMTP badly and read
    # as mojibake in several mail clients.
    return body.replace("—", ", ").replace("–", ", ")


# How much weight the address's provenance carries. Recorded per record in
# `verification_status`, and shown in the review workbook, because "where did this
# address come from" is the first question to ask about a cold-email list.
#
#   official_source  seen on a page the company itself controls - their careers page,
#                    their blog, their own social account, their own GitHub org.
#   user_supplied    from the operator's own lead list. They vouch for it; it has not
#                    been independently re-confirmed here, and the workbook says so.
#   community_list   a third-party aggregated list (a GitHub "awesome" list, a
#                    LinkedIn round-up). Deliverable often enough, wrong often enough
#                    to need a human look - held.
#   unverified       provenance unknown. Held.
OFFICIAL = "official_source"
USER_SUPPLIED = "user_supplied"
COMMUNITY_LIST = "community_list"
UNVERIFIED = "unverified"

TRUSTED_PROVENANCE = (OFFICIAL, USER_SUPPLIED)


def status_for(suitability: str, company: dict, team_selection: str) -> tuple:
    """Whether this record may go into a send batch.

    blocked  no usable address - nothing to do until a contact is found.
    hold     deliverable, but something needs a human: a catch-all/role-alias inbox,
             an address from a third-party list, a keyword-guessed team, or a missing
             company-specific hook (which would make the email generic - the exact
             thing this campaign exists to avoid).
    ready    named contact or relevant hiring inbox, from a source worth trusting,
             with a hand-chosen team and a real hook.

    Nothing here ever upgrades a record. Everything that is not demonstrably fine is
    held, because the cost of holding a good lead for a day is a day, and the cost of
    sending a bad one is a company that remembers.
    """
    if not contact_rules.is_sendable(suitability):
        if suitability == contact_rules.REVIEW_REQUIRED:
            return HOLD, "address needs a human decision before sending"
        return BLOCKED, "no sendable address on record"

    reasons = []

    provenance = (company.get("verification_status") or UNVERIFIED).strip()
    if provenance not in TRUSTED_PROVENANCE:
        reasons.append(
            f"address provenance is {provenance!r}, not confirmed on a company-controlled page"
        )

    if team_selection != "explicit":
        reasons.append(f"team was chosen by {team_selection}, not by research")
    if not _squash(company.get("hook") or ""):
        reasons.append("no company-specific hook - email would read as generic")

    if reasons:
        return HOLD, "; ".join(reasons)
    return READY, "named/relevant contact, trusted source, researched team and hook"


def process(companies: list, cfg: dict) -> list:
    resume_path = cfg["resume"]
    institution_short = cfg["signature"]["institution_short"]

    results = []
    for company in companies:
        if not company.get("company"):
            raise ValueError(f"Company record missing the required 'company' field: {company!r}")

        chosen = select_team(company, cfg)
        team = chosen["team"]

        suitability, suitability_reason = contact_rules.classify(
            company.get("email") or "",
            verification_source=company.get("verification_source") or "",
            contact_name=company.get("contact_name") or "",
        )

        status, status_reason = status_for(suitability, company, chosen["selection"])

        results.append({
            **company,
            "domain_bucket": company["domain"],
            "team_id": team["id"],
            "team_label": team["label"],
            "team_selection": chosen["selection"],
            "team_scores": chosen["scores"],
            "subject": build_subject(team["label"], institution_short),
            "email_draft": build_body(company, team, cfg),
            "resume_path": resume_path,
            "contact_suitability": suitability,
            "contact_suitability_reason": suitability_reason,
            "outreach_status": status,
            "outreach_status_reason": status_reason,
        })

    return results


def load_config(path: str) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, nargs="+", help="company database JSON file(s) or globs")
    ap.add_argument("--config", required=True, help="corporate_config.yaml")
    ap.add_argument("--output", required=True, help="output emails JSON")
    args = ap.parse_args()

    companies = []
    for pattern in args.input:
        # Accept globs as well as literal paths, the same as company_db.py and
        # build_workbook.py - the three are always pointed at the same files, so they
        # must accept the same arguments.
        for path in sorted(glob.glob(pattern)) or [pattern]:
            companies.extend(json.loads(Path(path).read_text(encoding="utf-8-sig")))

    cfg = load_config(args.config)
    results = process(companies, cfg)

    Path(args.output).write_text(
        json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8"
    )

    counts = {}
    for r in results:
        counts[r["outreach_status"]] = counts.get(r["outreach_status"], 0) + 1
    print(f"Generated {len(results)} corporate emails -> {args.output}")
    for status in (READY, HOLD, BLOCKED):
        if counts.get(status):
            print(f"  {status}: {counts[status]}")


if __name__ == "__main__":
    main()
