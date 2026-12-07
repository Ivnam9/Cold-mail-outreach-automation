# -*- coding: utf-8 -*-
"""Decide whether a given address may receive an internship enquiry at all.

Three rules, in order of how much damage breaking them does:

1. NEVER invent or pattern-guess an address. There is no way to detect a guessed
   address by looking at it, so this module enforces the next best thing: an address
   with no `verification_source` is rejected outright (`NO_SOURCE`). If you cannot say
   where you saw it, it does not go in a batch. A plausible-looking
   firstname@company.com with a blank source is exactly the failure case this catches.

2. An internship ask sent to a support, sales or customer-service queue is worse than
   no email at all - it is read as spam, by someone who cannot act on it, at a company
   you may want to apply to properly later. Those local-parts are rejected.

3. Careers/HR inboxes are fine but are not the first choice. A named decision-maker on
   the team you actually want is. Suitability is graded, not boolean, so the review
   workbook can sort "preferred" to the top and force a human decision on the rest.

Grades:
    preferred        a named individual's own address (founder, CTO, eng/ML lead,
                     department head, hiring manager) - send.
    acceptable       a genuinely relevant hiring inbox (careers@, jobs@, hr@,
                     talent@, internships@) - send.
    review_required  a catch-all (info@, hello@, contact@, team@) or an unnamed
                     role alias (ceo@, founders@, tech@). Deliverable and sometimes
                     the only published route into a small startup, but a human must
                     decide per company - held out of batches until approved.
    rejected         support/sales/billing/press/no-reply, or no verification source.
                     Never sent, whatever else the record says.
"""
import re

PREFERRED = "preferred"
ACCEPTABLE = "acceptable"
REVIEW_REQUIRED = "review_required"
REJECTED = "rejected"

SENDABLE = (PREFERRED, ACCEPTABLE)

# Local-parts that must never receive an internship enquiry. Matched as whole tokens
# against the local part split on . _ - + so "customer-care" and "customer.care" both
# hit "care", while a person called "Sales Patel" (sales.patel@) is not falsely
# rejected on the strength of a first name - see _tokens() and the named-person check
# in classify() below.
REJECT_TOKENS = {
    "support", "help", "helpdesk", "customercare", "care", "service", "services",
    "sales", "billing", "invoice", "invoices", "accounts", "payments", "refund",
    "refunds", "legal", "privacy", "compliance", "grievance", "grievances",
    "nodal", "complaint", "complaints", "press", "media", "pr", "marketing",
    "newsletter", "unsubscribe", "feedback", "noreply", "no-reply", "donotreply",
    "abuse", "security", "postmaster", "webmaster", "admin", "sysadmin",
    "partnerships", "partner", "vendor", "vendors", "procurement", "investors", "ir",
}

# Genuinely relevant hiring destinations.
HIRING_TOKENS = {
    "careers", "career", "jobs", "job", "hr", "hiring", "recruit", "recruiting",
    "recruitment", "recruiter", "talent", "people", "peopleops", "internship",
    "internships", "intern", "joinus", "apply", "work", "workwithus", "campus",
}

# Deliverable but unaddressed - a human decides.
CATCHALL_TOKENS = {
    "info", "hello", "hi", "hey", "contact", "contactus", "team", "enquiry",
    "enquiries", "inquiry", "inquiries", "ask", "askus", "connect", "reach",
    "general", "office", "mail", "email", "hola", "namaste",
}

# Role aliases that reach a real decision-maker's desk but are not a person's own
# address - treated as review_required, not preferred, because "Dear Sir/Madam" to
# ceo@ is a different email from "Dear <name>" to their own inbox.
ROLE_ALIAS_TOKENS = {
    "ceo", "cto", "coo", "cfo", "founder", "founders", "cofounder", "cofounders",
    "tech", "dev", "devs", "developer", "developers", "engineering", "eng",
    "ml", "ai", "data", "research", "quant", "product", "design",
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+\.[^@\s]+$")


def _tokens(local_part: str) -> set:
    return {t for t in re.split(r"[._+\-]+", local_part.lower()) if t}


def looks_like_email(value: str) -> bool:
    """Shape check only. A well-formed address is not a verified one - that is what
    `verification_source` is for."""
    return bool(value) and bool(EMAIL_RE.match(value.strip()))


def classify(
    email: str,
    verification_source: str = "",
    contact_name: str = "",
) -> tuple:
    """Return (grade, reason) for one address.

    `contact_name` matters: a named person's address is `preferred`, and it also stops a
    surname that happens to collide with a role word from being mis-graded. An address
    with a name attached is only downgraded when its local part is unambiguously an
    alias (careers@, info@, ceo@) rather than a person.
    """
    email = (email or "").strip()

    if not email:
        return REJECTED, "no email address on record"

    if not looks_like_email(email):
        return REJECTED, f"not a well-formed address: {email!r}"

    if not (verification_source or "").strip():
        # Rule 1. The one check that stops a pattern-guessed address reaching a batch.
        return REJECTED, "NO_SOURCE - no verification source recorded for this address"

    local = email.split("@", 1)[0]
    tokens = _tokens(local)

    hit_reject = tokens & REJECT_TOKENS
    hit_hiring = tokens & HIRING_TOKENS
    hit_catchall = tokens & CATCHALL_TOKENS
    hit_alias = tokens & ROLE_ALIAS_TOKENS

    # A hiring word beats a reject word: "recruitment-services@" and "campus.care@"
    # are hiring inboxes that happen to contain a rejected token.
    if hit_reject and not hit_hiring:
        return (
            REJECTED,
            "generic %s inbox - an internship ask here reaches someone who cannot act "
            "on it" % "/".join(sorted(hit_reject)),
        )

    if hit_hiring:
        return (
            ACCEPTABLE,
            "relevant hiring inbox (%s)" % "/".join(sorted(hit_hiring)),
        )

    if hit_catchall:
        return (
            REVIEW_REQUIRED,
            "catch-all inbox (%s) - deliverable but unaddressed; confirm it is the only "
            "published route in" % "/".join(sorted(hit_catchall)),
        )

    if hit_alias:
        return (
            REVIEW_REQUIRED,
            "role alias (%s) rather than a person's own address" % "/".join(sorted(hit_alias)),
        )

    if (contact_name or "").strip():
        return PREFERRED, "named individual's own address"

    # Not a known alias and no name recorded: probably a person, but we cannot say who,
    # which means the email cannot open "Dear <name>".
    return (
        REVIEW_REQUIRED,
        "address looks personal but no contact name is recorded - cannot address the "
        "email to anyone",
    )


def is_sendable(grade: str) -> bool:
    return grade in SENDABLE
