# -*- coding: utf-8 -*-
"""Tests for the corporate internship pipeline (src/corporate/).

Covers the four things that would do real damage if they broke silently:
  - contact_rules: an unsourced address, a support/sales queue or a catch-all never
    reaches a send batch.
  - team_matcher: an explicitly researched team always beats a keyword guess.
  - email_generator: the subject format, the exact signature, the possessive, and that
    an untrustworthy record is held rather than marked ready.
  - make_batches: a company or address appearing twice, or already present in an
    earlier batch, is emailed once.

Fictional data only - no real companies, no network, no SMTP.

Run with: python -m unittest discover -s tests
"""
import csv
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from corporate import contact_rules  # noqa: E402
from corporate.company_db import find_duplicates, norm_company, validate  # noqa: E402
from corporate.email_generator import (  # noqa: E402
    build_subject, possessive, process, salutation,
)
from corporate.make_batches import dedupe, scan_history  # noqa: E402
from corporate.team_matcher import select_team  # noqa: E402

SOURCE = "https://example.test/careers (fictional)"


def make_config():
    return {
        "sender": {
            "name": "Jordan Rivera", "year": "third-year",
            "degree": "B.Tech. Example Engineering", "institution": "Example Institute",
            "minors": "dual minors in Example A and Example B",
            "credentials": {
                "cfa": "I am also preparing for an example certification.",
                "incoming_role": "I will be joining Example Corp as an intern in 2027.",
            },
        },
        "resume": "./resumes/common_resume.pdf",
        "projects": {
            "alpha": {"short": "an alpha project", "bullet": "I built alpha, reaching 1.5x."},
            "beta": {"short": "a beta project", "bullet": "I built beta, reaching 99%."},
        },
        "templates": {
            "intro": "My name is {name}, a {year} {degree} undergraduate at {institution}, "
                     "pursuing {minors}.",
            "interest": "I have been following {company_possessive} work in {focus}.",
            "ask": "I wanted to ask whether {company} would consider taking me on as an intern "
                   "with the {team_label} team. I am available to join immediately, and if you "
                   "think a different role would be a better fit, I would be glad to explore that.",
            "closing": "My resume is attached.\n\nWarm regards,\n{name}\n{degree}, {institution}\n"
                       "{minor_line}\n{institution_short} Email: {institution_email}\n"
                       "Email: {personal_email}\nPhone: {phone}\nLinkedIn: {linkedin}",
        },
        "signature": {
            "minor_line": "Dual Minor in Example A and Example B",
            "institution_short": "Example Institute",
            "institution_email": "jordan@example.edu",
            "personal_email": "jordan@example.com",
            "phone": "+1-555-010-0100",
            "linkedin": "https://www.linkedin.com/in/example/",
        },
        "domains": {
            "Fintech": {
                "credentials": ["incoming_role"],
                "teams": [
                    {"id": "data_ml", "label": "AI/ML & Data Science",
                     "keywords": ["machine learning", "models"],
                     "pitch": ["beta", "alpha"], "angle": "My background is applied ML."},
                    {"id": "swe_platform", "label": "Software Engineering & Platform",
                     "keywords": ["payments", "infrastructure"],
                     "pitch": ["alpha", "beta"], "angle": "I am comfortable in systems code."},
                ],
            },
            "Finance": {
                "credentials": ["cfa", "incoming_role"],
                "teams": [
                    {"id": "quant_research", "label": "Quantitative Research",
                     "keywords": ["quantitative", "trading"],
                     "pitch": ["alpha"], "angle": "Out of sample, after costs."},
                ],
            },
        },
    }


def make_company(**overrides):
    record = {
        "company": "ExampleFlow", "website": "https://exampleflow.test",
        "domain": "Fintech", "category": "Payments",
        "description": "Payments infrastructure for example merchants.",
        "focus": "payments infrastructure",
        "hook": "Your routing layer is a latency-sensitive decision system.",
        "team": "swe_platform", "team_reason": "Systems work.",
        "contact_name": "Riya Example", "contact_title": "Co-founder & CTO",
        "email": "riya@exampleflow.test", "email_type": "cto",
        "verification_status": "official_source", "verification_source": SOURCE,
        "contact_reason": "CTO owns the platform.",
        "hq": "Example City", "timezone": "Asia/Kolkata",
    }
    record.update(overrides)
    return record


class TestContactRules(unittest.TestCase):
    def test_unsourced_address_is_rejected(self):
        """The one check standing between a pattern-guessed address and a real send."""
        grade, reason = contact_rules.classify("riya@exampleflow.test", "", "Riya Example")
        self.assertEqual(grade, contact_rules.REJECTED)
        self.assertIn("NO_SOURCE", reason)
        self.assertFalse(contact_rules.is_sendable(grade))

    def test_support_and_sales_queues_are_rejected(self):
        for address in ("support@example.test", "sales@example.test",
                        "billing@example.test", "press@example.test"):
            grade, _ = contact_rules.classify(address, SOURCE)
            self.assertEqual(grade, contact_rules.REJECTED, address)

    def test_hiring_inboxes_are_acceptable(self):
        for address in ("careers@example.test", "jobs@example.test", "hr@example.test",
                        "talent@example.test", "work@example.test"):
            grade, _ = contact_rules.classify(address, SOURCE)
            self.assertEqual(grade, contact_rules.ACCEPTABLE, address)

    def test_hiring_word_beats_a_rejected_word(self):
        """campus.care@ is a campus hiring inbox that happens to contain 'care'."""
        grade, _ = contact_rules.classify("campus.care@example.test", SOURCE)
        self.assertEqual(grade, contact_rules.ACCEPTABLE)

    def test_named_person_is_preferred_over_an_inbox(self):
        grade, _ = contact_rules.classify("riya@exampleflow.test", SOURCE, "Riya Example")
        self.assertEqual(grade, contact_rules.PREFERRED)

    def test_catchall_and_role_alias_need_review(self):
        for address in ("info@example.test", "hello@example.test", "ceo@example.test",
                        "founders@example.test", "developers@example.test"):
            grade, _ = contact_rules.classify(address, SOURCE)
            self.assertEqual(grade, contact_rules.REVIEW_REQUIRED, address)
            self.assertFalse(contact_rules.is_sendable(grade))

    def test_personal_looking_address_with_no_name_needs_review(self):
        """We cannot write "Dear ..." to someone whose name we never recorded."""
        grade, reason = contact_rules.classify("nikolaos@example.test", SOURCE, "")
        self.assertEqual(grade, contact_rules.REVIEW_REQUIRED)
        self.assertIn("no contact name", reason)

    def test_blank_and_malformed_addresses_are_rejected(self):
        for address in ("", "   ", "not-an-email", "a@b"):
            grade, _ = contact_rules.classify(address, SOURCE)
            self.assertEqual(grade, contact_rules.REJECTED, repr(address))


class TestTeamMatcher(unittest.TestCase):
    def test_explicit_team_wins_over_keywords(self):
        """The description is full of ML words, but research chose the platform team."""
        cfg = make_config()
        company = make_company(
            team="swe_platform",
            description="machine learning models machine learning models",
        )
        chosen = select_team(company, cfg)
        self.assertEqual(chosen["team"]["id"], "swe_platform")
        self.assertEqual(chosen["selection"], "explicit")

    def test_keyword_route_reads_the_description_not_the_label(self):
        cfg = make_config()
        company = make_company(team="", category="Fintech",
                               description="We build machine learning models for risk.",
                               focus="machine learning")
        chosen = select_team(company, cfg)
        self.assertEqual(chosen["team"]["id"], "data_ml")
        self.assertEqual(chosen["selection"], "keyword")

    def test_no_keyword_match_falls_back_and_says_so(self):
        cfg = make_config()
        company = make_company(team="", description="Nothing matches here.",
                               focus="", category="")
        chosen = select_team(company, cfg)
        self.assertEqual(chosen["selection"], "fallback")

    def test_unknown_team_and_domain_raise(self):
        cfg = make_config()
        with self.assertRaises(ValueError):
            select_team(make_company(team="no_such_team"), cfg)
        with self.assertRaises(ValueError):
            select_team(make_company(domain="NoSuchDomain"), cfg)


class TestPossessive(unittest.TestCase):
    def test_s_ending_takes_a_bare_apostrophe(self):
        self.assertEqual(possessive("Estee Advisors"), "Estee Advisors'")
        self.assertEqual(possessive("Traces"), "Traces'")

    def test_other_endings_take_apostrophe_s(self):
        self.assertEqual(possessive("Stripe"), "Stripe's")
        self.assertEqual(possessive("Fireworks AI"), "Fireworks AI's")


class TestSalutation(unittest.TestCase):
    def test_named_contact(self):
        self.assertEqual(salutation("Riya Example"), "Dear Riya Example,")

    def test_mononym(self):
        self.assertEqual(salutation("Priyesh"), "Dear Priyesh,")

    def test_parenthetical_is_stripped_from_the_greeting(self):
        self.assertEqual(
            salutation("Sawan Rauniyar (Co-Founder and CTO)"), "Dear Sawan Rauniyar,"
        )

    def test_no_name_falls_back_to_team_never_to_prof(self):
        for value in (None, "", "   "):
            self.assertEqual(salutation(value), "Dear Team,")
        self.assertNotIn("Prof.", salutation("Riya Example"))


class TestSubject(unittest.TestCase):
    def test_format_names_the_team(self):
        self.assertEqual(
            build_subject("Quantitative Finance", "Example Institute"),
            "Internship Opportunities | Quantitative Finance | Example Institute",
        )


class TestGeneration(unittest.TestCase):
    def test_full_record_is_ready_and_well_formed(self):
        cfg = make_config()
        out = process([make_company()], cfg)[0]
        self.assertEqual(out["outreach_status"], "ready")
        self.assertEqual(out["contact_suitability"], "preferred")
        self.assertEqual(out["team_label"], "Software Engineering & Platform")
        self.assertEqual(out["resume_path"], "./resumes/common_resume.pdf")
        self.assertEqual(out["domain_bucket"], "Fintech")

    def test_body_contains_every_element_the_brief_requires(self):
        cfg = make_config()
        body = process([make_company()], cfg)[0]["email_draft"]
        self.assertTrue(body.startswith("Dear Riya Example,"))
        self.assertIn("My name is Jordan Rivera", body)                 # introduction
        self.assertIn("ExampleFlow's work in payments infrastructure", body)  # why them
        self.assertIn("Your routing layer", body)                       # company hook
        self.assertIn("Software Engineering & Platform team in particular", body)
        self.assertIn("I built alpha", body)                            # relevant projects
        self.assertIn("available to join immediately", body)            # availability
        self.assertIn("different role would be a better fit", body)     # flexibility
        self.assertIn("resume is attached", body)                       # resume
        self.assertIn("LinkedIn: https://www.linkedin.com/in/example/", body)

    def test_signature_block_is_exact(self):
        cfg = make_config()
        body = process([make_company()], cfg)[0]["email_draft"]
        self.assertTrue(body.endswith(
            "Warm regards,\n"
            "Jordan Rivera\n"
            "B.Tech. Example Engineering, Example Institute\n"
            "Dual Minor in Example A and Example B\n"
            "Example Institute Email: jordan@example.edu\n"
            "Email: jordan@example.com\n"
            "Phone: +1-555-010-0100\n"
            "LinkedIn: https://www.linkedin.com/in/example/"
        ), repr(body[-320:]))

    def test_no_em_or_en_dashes_survive(self):
        cfg = make_config()
        company = make_company(hook="Your routing layer — the good part – is fast.")
        body = process([company], cfg)[0]["email_draft"]
        self.assertNotIn("—", body)
        self.assertNotIn("–", body)

    def test_domain_credentials_are_applied_per_domain(self):
        cfg = make_config()
        fintech = process([make_company()], cfg)[0]["email_draft"]
        finance = process([make_company(
            domain="Finance", team="quant_research",
            description="quantitative trading", focus="systematic trading")], cfg)[0]["email_draft"]
        self.assertNotIn("example certification", fintech)   # cfa is Finance-only
        self.assertIn("example certification", finance)
        self.assertIn("Example Corp as an intern", finance)

    def test_unsourced_email_blocks_the_record(self):
        cfg = make_config()
        out = process([make_company(verification_source="", verification_status="unverified")], cfg)[0]
        self.assertEqual(out["outreach_status"], "blocked")

    def test_missing_hook_is_held_not_sent(self):
        cfg = make_config()
        out = process([make_company(hook="")], cfg)[0]
        self.assertEqual(out["outreach_status"], "hold")
        self.assertIn("generic", out["outreach_status_reason"])

    def test_keyword_chosen_team_is_held(self):
        cfg = make_config()
        out = process([make_company(team="")], cfg)[0]
        self.assertEqual(out["outreach_status"], "hold")
        self.assertIn("not by research", out["outreach_status_reason"])

    def test_third_party_list_provenance_is_held(self):
        cfg = make_config()
        out = process([make_company(verification_status="community_list")], cfg)[0]
        self.assertEqual(out["outreach_status"], "hold")
        self.assertIn("provenance", out["outreach_status_reason"])

    def test_catchall_inbox_is_held(self):
        cfg = make_config()
        out = process([make_company(
            contact_name=None, email="info@exampleflow.test", email_type="generic_inbox")], cfg)[0]
        self.assertEqual(out["outreach_status"], "hold")

    def test_missing_company_name_raises(self):
        cfg = make_config()
        with self.assertRaises(ValueError):
            process([make_company(company="")], cfg)

    def test_unknown_project_in_a_pitch_raises(self):
        cfg = make_config()
        cfg["domains"]["Fintech"]["teams"][1]["pitch"] = ["no_such_project"]
        with self.assertRaises(ValueError):
            process([make_company()], cfg)


class TestDatabaseValidation(unittest.TestCase):
    def test_email_without_source_is_an_error(self):
        problems = validate([make_company(verification_source="")], make_config())
        self.assertTrue(any("verification_source" in p and p.startswith("ERROR") for p in problems))

    def test_missing_required_field_is_an_error(self):
        problems = validate([make_company(website="")], make_config())
        self.assertTrue(any("website" in p and p.startswith("ERROR") for p in problems))

    def test_clean_record_has_no_errors(self):
        problems = validate([make_company()], make_config())
        self.assertEqual([p for p in problems if p.startswith("ERROR")], [])

    def test_norm_company_collapses_legal_suffixes_only(self):
        self.assertEqual(norm_company("Setu Technologies"), norm_company("Setu"))
        self.assertEqual(norm_company("Stripe, Inc."), "stripe")
        self.assertNotEqual(norm_company("Alpha Capital"), norm_company("Beta Capital"))

    def test_duplicate_detection_across_domains(self):
        records = [
            make_company(company="DupCo", email="a@dup.test", website="https://dup.test"),
            make_company(company="DupCo", domain="Finance", team="quant_research",
                         email="b@dup.test", website="https://www.dup.test/about"),
        ]
        dupes = find_duplicates(records)
        self.assertIn("dupco", dupes["company"])
        self.assertIn("dup.test", dupes["website"])


class TestBatchDeduplication(unittest.TestCase):
    def _record(self, company, email, status="ready", domain="Fintech"):
        return {"company": company, "email": email, "domain": domain,
                "outreach_status": status, "contact_name": "X", "subject": "S",
                "email_draft": "B", "resume_path": "r.pdf", "timezone": "Asia/Kolkata"}

    def test_same_address_twice_is_sent_once(self):
        kept, skipped = dedupe(
            [self._record("A Co", "same@x.test"), self._record("B Co", "same@x.test")], set())
        self.assertEqual(len(kept), 1)
        self.assertIn("duplicate address", skipped[0][1])

    def test_same_company_across_two_domains_is_sent_once(self):
        kept, skipped = dedupe(
            [self._record("DualCo", "one@x.test"),
             self._record("DualCo", "two@x.test", domain="AI_ML")], set())
        self.assertEqual(len(kept), 1)
        self.assertIn("duplicate company", skipped[0][1])

    def test_better_researched_record_is_the_one_kept(self):
        kept, _ = dedupe(
            [self._record("DualCo", "held@x.test", status="hold"),
             self._record("DualCo", "ready@x.test", status="ready")], set())
        self.assertEqual(kept[0]["email"], "ready@x.test")

    def test_address_in_history_is_dropped(self):
        kept, skipped = dedupe([self._record("A Co", "old@x.test")], {"old@x.test"})
        self.assertEqual(kept, [])
        self.assertIn("earlier batch", skipped[0][1])

    def test_scan_history_reads_batch_and_sent_log_csvs(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            with open(d / "batch_03.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["send", "name", "email"])
                w.writeheader()
                w.writerow({"send": "yes", "name": "N", "email": "Batch@X.test"})
            with open(d / "sent_log_batch_03.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["email", "status"])
                w.writeheader()
                w.writerow({"email": "logged@x.test", "status": "sent"})
            seen = scan_history([str(d), str(d / "does-not-exist")])
        self.assertEqual(seen, {"batch@x.test", "logged@x.test"})


if __name__ == "__main__":
    unittest.main()
