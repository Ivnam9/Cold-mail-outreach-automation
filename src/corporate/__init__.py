# -*- coding: utf-8 -*-
"""Corporate internship outreach (Fintech / Finance / AI_ML).

A sibling campaign to the university/professor outreach in src/generate/, sharing its
infrastructure and none of its wording:

  reused unchanged   src/classify/domain_classifier.py  (keyword scoring -> team match)
                     src/schedule/scheduling.py         (Tue/Thu recipient-local window)
                     src/send/send_batch.py             (SMTP, attachment, sent-log dedup)
                     src/export/build_workbook.py       (header/fill/wrap styling)

  corporate-only     company_db.py        company database load + validation + dedup
                     contact_rules.py     is this address OK to send an internship ask to
                     team_matcher.py      which team inside the company is the right fit
                     email_generator.py   corporate subject + body
                     build_workbook.py    review workbook with the corporate columns
                     make_batches.py      per-domain send batches + cross-batch dedup

src/generate/email_generator.py and config.yaml are NOT touched or read by anything in
this package, so the university campaign behaves exactly as it did before.
"""
