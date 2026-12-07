# -*- coding: utf-8 -*-
"""Pick the team inside a company that the sender's background actually fits.

This is the part of corporate outreach that a mail merge cannot do. "Do you have an
internship?" sent to a company is a different email from "your payment-routing team
looks like where my C++ and latency work would be useful" sent to the person who runs
that team, and only the second one is worth sending.

Two routes to a team, in priority order:

  1. The company record names one: {"team": "swe_platform"}. This is what a
     researched record does - a human read the company's product pages and chose. It
     always wins, and `selection = "explicit"` records that a person decided.

  2. Nothing named: score the company's own description text against each team's
     `keywords`, using the SAME substring scorer the university campaign uses to bucket
     a professor's bio (src/classify/domain_classifier.score_bio). Highest score wins,
     ties break in config order, and `selection = "keyword"` marks it as a guess.

Route 2 exists so a several-hundred-company database has a usable default without being
hand-annotated end to end. It is explicitly the weaker route: `selection` travels all
the way into the review workbook so a reviewer can see which emails were aimed by hand
and which were aimed by keyword, and `make_batches.py` can be told to only ship the
former (--explicit-teams-only).

The lesson from the university campaign applies here verbatim: classifying by the label
(a company's sector tag) rather than by what the thing actually does sent the most
specific version of the pitch to the wrong bucket. A sector tag of "Fintech" says
nothing about whether the right team is payments infrastructure, credit risk modelling
or quant research - only the product description does.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from classify.domain_classifier import score_bio  # noqa: E402

EXPLICIT = "explicit"
KEYWORD = "keyword"
FALLBACK = "fallback"


def teams_for_domain(cfg: dict, domain: str) -> list:
    domains = cfg["domains"]
    if domain not in domains:
        raise ValueError(
            f"Unknown domain {domain!r}; config defines {sorted(domains)}. "
            f"A company record's 'domain' must match a configured domain exactly."
        )
    teams = domains[domain].get("teams") or []
    if not teams:
        raise ValueError(f"Domain {domain!r} has no 'teams' configured.")
    return teams


def team_by_id(cfg: dict, domain: str, team_id: str) -> dict:
    for team in teams_for_domain(cfg, domain):
        if team["id"] == team_id:
            return team
    known = [t["id"] for t in teams_for_domain(cfg, domain)]
    raise ValueError(
        f"Unknown team {team_id!r} for domain {domain!r}; configured teams are {known}."
    )


def match_text(company: dict) -> str:
    """The text a keyword match is run against: what the company does, not what it is
    labelled. `description` first because it is the researched sentence; `category` and
    the company's own tagline are appended as weaker signal."""
    return " ".join(
        str(company.get(field) or "")
        for field in ("description", "focus", "category", "tagline")
    )


def select_team(company: dict, cfg: dict) -> dict:
    """Return {"team": <team dict>, "selection": EXPLICIT|KEYWORD|FALLBACK,
    "scores": {team_id: hits}}."""
    domain = company.get("domain")
    teams = teams_for_domain(cfg, domain)

    explicit = (company.get("team") or "").strip()
    if explicit:
        return {
            "team": team_by_id(cfg, domain, explicit),
            "selection": EXPLICIT,
            "scores": {},
        }

    # Reuse the university classifier's scorer by presenting each team as a
    # "domain" of keywords.
    as_domains = {t["id"]: {"keywords": t.get("keywords", [])} for t in teams}
    scores = score_bio(match_text(company), as_domains)

    if not scores:
        return {"team": teams[0], "selection": FALLBACK, "scores": {}}

    best = max(scores, key=lambda tid: (scores[tid], -[t["id"] for t in teams].index(tid)))
    return {
        "team": team_by_id(cfg, domain, best),
        "selection": KEYWORD,
        "scores": scores,
    }
