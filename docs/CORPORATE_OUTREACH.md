# Corporate internship outreach (Fintech / Finance / AI_ML)

A second campaign alongside the university/professor outreach, for corporate internships
rather than research collaborations. It reuses this repo's infrastructure and shares none
of its wording.

The difference that matters is not the salutation. A professor email asks to join work
that is already described on a public page. A corporate internship email has to argue
that a specific team inside a company should take an intern — which means knowing what
the company actually builds, picking the team where the sender's background is genuinely
useful, and writing to someone who can act on it. Everything below exists to make those
three things hard to get wrong, and to make it obvious when they have not been done.

## What is reused and what is new

Reused unchanged — not forked, not copied:

| Module | What it gives the corporate campaign |
|---|---|
| `src/classify/domain_classifier.py` | `score_bio()` does the keyword scoring behind fallback team matching |
| `src/schedule/scheduling.py` | `resolve_zone()` — timezone lookup and validation, so both campaigns read a `timezone` column identically |
| `src/send/send_batch.py` | `build_message`, `load_already_sent`, `log_send`, `require_env` — SMTP, resume attachment, per-batch sent-log |
| `src/export/build_workbook.py` | header fill, font and wrap styling, so both workbooks look alike |

New, in `src/corporate/`:

| Module | Responsibility |
|---|---|
| `company_db.py` | load, validate and deduplicate the company database |
| `contact_rules.py` | may this address receive an internship enquiry at all |
| `team_matcher.py` | which team inside the company is the right one |
| `email_generator.py` | corporate subject line and body |
| `scheduling.py` | the configurable send window (see below) |
| `send_batch.py` | the corporate send entry point — reuses the mailer above, applies the corporate window |
| `build_workbook.py` | review workbook with the corporate columns |
| `make_batches.py` | per-domain send batches, cross-batch dedup, plain-text review file |

`src/generate/email_generator.py` and `config.yaml` are neither read nor modified by any
of this, so the university campaign behaves exactly as it did before. The test suite
asserts it: `git diff` against the university source is empty, and all of its original
tests still pass.

### Why this is not a third `mode`

The repo already has a `mode` field with `"university"` and `"company"` values. Adding
`"corporate"` as a third was the obvious move and the wrong one. The corporate body has a
different shape (team-targeted opening, researched per-company hook, immediate
availability, role flexibility, LinkedIn), the record schema carries ten fields the
university schema has no use for, and `src/generate/email_generator.py` is covered by
tests asserting byte-identical output. Branching every function in that file on a third
mode would have put a working campaign at risk to save one file.

## The three guards

Most of this pipeline is refusals. Each one exists because the failure it prevents is
expensive and silent.

### 1. An address with no source is treated as guessed

`contact_rules.classify()` rejects any address whose record has no `verification_source`.
There is no way to look at `firstname@company.com` and tell whether it was found or
invented, so the check is on the provenance instead: if you cannot say where you saw it,
it does not go in a batch. This is the single most important line in the package.

`verification_status` then grades how much the source is worth:

| value | meaning | effect |
|---|---|---|
| `official_source` | seen on a page the company controls — careers page, own blog, own GitHub org, own social account | can be `ready` |
| `user_supplied` | from the operator's own lead list; not independently re-confirmed | can be `ready`, flagged in the workbook |
| `community_list` | a third-party aggregated list | always `hold` |
| `unverified` | provenance unknown | always `hold` |

### 2. Wrong inbox is worse than no email

An internship ask in a support or sales queue is read as spam, by someone who cannot act
on it, at a company you may want to apply to properly later. Those local parts are
rejected outright. Hiring inboxes are fine but second choice; a named decision-maker on
the team in question is first. Suitability is graded, not boolean:

- `preferred` — a named individual's own address
- `acceptable` — a real hiring inbox (`careers@`, `jobs@`, `hr@`, `talent@`, `internships@`)
- `review_required` — a catch-all (`info@`, `hello@`, `team@`) or an unnamed role alias
  (`ceo@`, `founders@`, `tech@`): deliverable, often the only published route into a small
  startup, but a human decides per company
- `rejected` — support/sales/billing/press/no-reply, or no source

A hiring word beats a rejected word, so `campus.care@` is read as a campus hiring inbox
rather than a customer-care queue.

### 3. A generic email is held, not sent

Every record carries a `hook`: one researched sentence, specific to that company, that
appears nowhere else in the batch. It is the only part of the email unique to the
recipient. A record without one is held, because an email with the hook missing is a mail
merge — the exact thing this campaign exists not to be.

The same applies to team selection. A team chosen by research (`"team": "ai_infra"` on the
record) is `explicit` and can be sent. A team chosen by keyword matching is a guess, is
labelled as one in the workbook, and is held. This is the university campaign's hardest
lesson applied again: classifying by the label rather than by what the thing actually does
sent the most specific version of the pitch to the wrong bucket. A sector tag of "Fintech"
says nothing about whether the right team is payments infrastructure, credit risk
modelling or quant research — only the product description does.

Those three guards combine into `outreach_status`:

- **`ready`** — named or relevant contact, source worth trusting, hand-chosen team, real hook
- **`hold`** — deliverable, but at least one of the above is missing; the reason is recorded
- **`blocked`** — no usable address; nothing to do until a contact is found

Nothing upgrades a record. The cost of holding a good lead for a day is a day; the cost of
sending a bad one is a company that remembers.

## Duplicate protection

The brief is "no duplicate companies, contacts or addresses across batches", and the
existing per-batch sent-log only covers re-runs of the same batch. Three layers:

1. **Within a run** — one row per normalized company and one per address, across all three
   domains at once. A company in both the Fintech and AI_ML lists is emailed once, keeping
   whichever record is better researched (`ready` beats `hold` beats `blocked`).
2. **Against history** — every `batch_*.csv` and `sent_log_*.csv` under each `--history`
   directory is scanned and any address already present is dropped. This is what stops
   batch 17 re-mailing someone from batches 1–16, the university campaign's included. If a
   history file cannot be parsed it says so, loudly, because silently weaker dedup is worse
   than none.
3. **At send time** — `send_batch.py`'s own `sent_log_<batch>.csv`, unchanged.

A row dropped by layer 1 or 2 is written to `batch_<n>_corporate_skipped.csv` with its
reason. Nothing is discarded silently: "why is this company missing" is a question you
will ask.

Company-name normalization is deliberately dumb — lowercase, strip punctuation, strip one
trailing legal suffix. `Setu` and `Setu Technologies` collapse; nothing is stemmed or
fuzzy-matched, because a false merge silently drops a real company from the campaign.

## Usage

```bash
cp config.corporate.example.yaml corporate_config.yaml   # then fill in your own details
```

```bash
# 1. Validate the company database: required fields, unknown domains, unsourced
#    addresses, and duplicate company / email / website across every file at once.
python -m corporate.company_db \
    --input '../data_corporate/companies_*.json' \
    --config ../corporate_config.yaml --strict
```

```bash
# 2. Generate subject + body + team + status per company.
python -m corporate.email_generator \
    --input '../data_corporate/companies_*.json' \
    --config ../corporate_config.yaml \
    --output ../data_corporate/emails_all.json
```

```bash
# 3. Review workbook: one sheet per domain, sorted ready -> hold -> blocked.
python -m corporate.build_workbook \
    --input ../data_corporate/emails_all.json \
    --output ../data_corporate/Corporate_Outreach_Batch17.xlsx
```

```bash
# 4. Per-domain send batches + the plain-text review copy. Every row starts send=no.
python -m corporate.make_batches \
    --input ../data_corporate/emails_all.json \
    --batch-no 17 --outdir ../data_corporate \
    --history ../data --history ../data_corporate --include-hold
```

```bash
# 5. Read the .txt, approve rows by hand in the CSV, then send.
python src/corporate/send_batch.py --batch data_corporate/batch_17_corporate_fintech.csv
```

Run steps 1–4 from `src/` (or with `PYTHONPATH=src`). Step 5 runs from the repo root.
Each domain gets its own `sent_log_`, so the three batches cannot double-send each other.

Add `--dry-run` to step 5 to see exactly what would go out, and what is being held and
why, without opening an SMTP connection.

`--approve-ready` flips `send=yes` on `ready` rows in one go. It is opt-in, and reading the
review file first is the whole point of having one.

## The send window

Corporate mail goes out on **Tuesday, Wednesday and Thursday, 07:30–09:30 in the
recipient's own local time**. The university campaign keeps its narrower Tuesday/Thursday
window, hard-coded in `src/schedule/scheduling.py`, and nothing in the corporate config
can change it.

Set it in `corporate_config.yaml`:

```yaml
send_window:
  days: [tue, wed, thu]     # any of mon tue wed thu fri sat sun
  start: "07:30"            # earliest local send time
  end: "09:30"              # latest local send time
```

Omit the block and you get that default. An unknown day name raises rather than being
dropped, so a typo'd `thrusday` fails on the spot instead of silently removing a third of
the week's sending.

Two things follow from the window being evaluated at send time, in the recipient's zone:

- **A wider window is more chances, not more mail.** Each address is still contacted
  exactly once — the `sent_log_` is what prevents a second email, not the calendar. Adding
  Wednesday means a row whose morning was missed on Tuesday goes out a day sooner instead
  of waiting for Thursday.
- **One run does not drain the batch.** A run sends only what is due at that moment, so
  `America/New_York` rows and `Asia/Kolkata` rows become due about ten and a half hours
  apart. Run the sender a few times across the morning, or from cron, and it picks up each
  zone as it opens. Rows that are not due are reported as held, never logged, and are
  queued again on the next run.

With nothing due, the sender prints the next opening per timezone, so `Queued: 0` can be
told apart from a fault.

Why a second entry point rather than a flag on the shared mailer: `src/send/send_batch.py`
is what puts mail in front of professors, and its Tuesday/Thursday behaviour is asserted by
its own tests. A flag on it would mean every corporate run carried the power to retime the
university campaign. `src/corporate/send_batch.py` costs one file and removes that
possibility — it imports the SMTP, logging and environment code from the university mailer
unchanged, so a fix there still applies to both.

## Company record schema

Required: `company`, `website`, `domain` (`Fintech` | `Finance` | `AI_ML`), `category`.

Research fields: `description` (what they actually do — team matching reads this, so a
sector label pasted here produces a badly aimed email), `focus` (short noun phrase for the
email's interest line), `hook` (the one company-specific sentence), `team` + `team_reason`.

Contact fields: `contact_name`, `contact_title`, `email` (nullable — `null` is a valid and
honest value), `email_type`, `verification_status`, `verification_source`, `contact_reason`.

Logistics: `hq`, `timezone` (an IANA name; without it a record can be generated and
reviewed but never sent, by design), `notes`.

See `examples/sample_corporate_companies.json` for five fictional records covering a
`ready` record, a `hold` record missing its hook and team, and a `blocked` record whose
address has no source.

## Config

`corporate_config.yaml` holds:

- `sender` — name, year, degree, institution, minors, plus optional `credentials`
  (e.g. a CFA line applied only to the Finance domain)
- `resume` — **one** common resume for all three domains. Corporate Mode deliberately does
  not route per-domain resumes the way university mode does; the personalization lives in
  the body and the team match, not in a different PDF
- `projects` — each with a `short` noun phrase and a one-sentence `bullet` carrying a
  concrete, checkable result
- `templates` — `intro`, `interest`, `ask`, `closing`. `{company_possessive}` is the
  company name already inflected (`Stripe's`, but `Estee Advisors'`)
- `signature` — the signature block's field values, reproduced verbatim
- `domains` — per domain, which `credentials` apply and the team catalogue. Each team has a
  `label` (goes straight into the subject line), `keywords` (fallback routing only),
  `pitch` (ordered project ids — the first two are quoted) and an `angle` (one sentence on
  why this background suits this kind of team)

Two rules for the config, both learned by writing a bad email and reading it back:

- **Angles carry no numbers.** Numbers belong in the project bullets. An angle that
  repeats a bullet's figure produces a paragraph that says "8.7x" twice, and a hook that
  also mentions it says it three times.
- **Bullets must stand alone.** A bullet beginning "On the same car…" reads fine as the
  second sentence and is a dangling reference as the first. Pitch ordering is config, so
  any bullet can end up first.

## Email shape

```
Dear <name>,                        ... or "Dear Team," for a hiring inbox. Never "Dear Prof."
I hope you are doing well. <intro>  who the sender is
<interest> <hook>                   why this company, ending in the researched sentence
<team line> <angle> <2 bullets>     the team, why it fits, and the evidence
<credentials>                       domain-specific (CFA for Finance, incoming role)
<ask>                               would you take an intern; available immediately;
                                    open to another team if you'd suggest one
<closing + signature>               resume attached, LinkedIn, exact signature block
```

Subject: `Internship Opportunities | <team label> | <institution>`. The team is the
specific part, which is the point — a subject reading only `Internship Opportunity | IIT
Bombay` is indistinguishable from every other student's email in that inbox.

Em and en dashes are replaced before output, same as the university generator: they
survive SMTP badly and render as mojibake in several clients.

## Testing

```bash
python -m unittest discover -s tests
```

`tests/test_corporate_mode.py` covers the four things that would do real damage silently:
an unsourced address or a support queue reaching a batch; a keyword guess overriding a
researched team; the subject format, exact signature and possessive; and a company or
address being emailed twice across domains or across batches. Fictional data only — no
network, no SMTP, no real company.
