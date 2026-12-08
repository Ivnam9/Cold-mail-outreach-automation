# -*- coding: utf-8 -*-
"""Batch sender for the corporate campaign, with a configurable send window.

Identical to `src/send/send_batch.py` in everything that touches the outside
world - it imports that module's SMTP message construction, environment
handling and sent-log writer rather than copying them, so a fix there applies
here too. The ONLY difference is which moments count as due:

    university  Tue/Thu 7:30-9:30 AM, recipient-local, hard-coded
    corporate   whatever `send_window` in corporate_config.yaml says,
                defaulting to Tue/Wed/Thu 7:30-9:30 AM, recipient-local

Why a separate file rather than a flag on the shared sender: that sender is
what puts mail in front of professors, it is covered by tests asserting the
Tue/Thu behaviour, and a flag on it would mean every corporate run carried the
power to change the university campaign's timing. A second entry point costs
one file and removes that possibility.

Usage (from the repo root):
    python src/corporate/send_batch.py --batch data_corporate/batch_17_corporate_fintech.csv

Same guarantees as the university sender: rows with send != yes are skipped,
rows already in sent_log_<batch>.csv are skipped, and each run only sends what
is due at that moment - so run it periodically from cron and it picks up newly
due rows on its own.
"""
import argparse
import csv
import os
import smtplib
import ssl
import sys
import time as time_mod
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Reused unchanged from the university sender - not reimplemented.
from send.send_batch import (  # noqa: E402
    build_message,
    load_already_sent,
    log_send,
    require_env,
)
from corporate.scheduling import (  # noqa: E402
    describe_window,
    is_due_now,
    next_window_start,
    window_from_config,
)

DEFAULT_CONFIG = "corporate_config.yaml"


def load_window(config_path: str) -> dict:
    """Read the send window from the corporate config.

    A missing config file is not fatal: the batch CSV carries everything
    needed to send, so we fall back to the default window and say so.
    """
    path = Path(config_path)
    if not path.exists():
        print(
            f"note: {config_path} not found - using the default send window",
            file=sys.stderr,
        )
        return window_from_config({})
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return window_from_config(cfg)


def build_queue(rows, already_sent, window, now_utc=None):
    """Filter batch rows down to those eligible right now.

    Mirrors the university sender's checks in the same order, differing only in
    the window used. Returns (queue, skipped) where skipped is (row, reason)
    pairs for reporting; skipped rows are never logged, so a row outside its
    window today is simply picked up on a later run.
    """
    queue, skipped = [], []

    for row in rows:
        if (row.get("send") or "").strip().lower() != "yes":
            skipped.append((row, "send != yes"))
            continue

        if row.get("email") in already_sent:
            skipped.append((row, "already sent"))
            continue

        if not (row.get("subject") and row.get("email_body")
                and row.get("resume_path")):
            skipped.append((row, "missing subject/email_body/resume_path"))
            continue

        tz_name = (row.get("timezone") or "").strip()
        if not tz_name:
            skipped.append((row, "missing timezone - cannot verify send window"))
            continue

        try:
            due = is_due_now(tz_name, window, now_utc=now_utc)
        except ValueError as e:
            skipped.append((row, f"invalid timezone: {e}"))
            continue

        if not due:
            skipped.append(
                (row, f"outside {describe_window(window)} window ({tz_name})")
            )
            continue

        queue.append(row)

    return queue, skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", required=True, help="path to the batch CSV")
    ap.add_argument("--config", default=DEFAULT_CONFIG,
                    help=f"corporate config holding send_window (default {DEFAULT_CONFIG})")
    ap.add_argument("--delay", type=int, default=60,
                    help="seconds between sends (default 60)")
    ap.add_argument("--limit", type=int, default=None,
                    help="send only the first N queued rows")
    ap.add_argument("--dry-run", action="store_true",
                    help="show what would send, open no SMTP connection")
    args = ap.parse_args()

    window = load_window(args.config)
    print(f"Send window: {describe_window(window)}")

    batch_path = Path(args.batch)
    batch_name = batch_path.stem
    log_path = batch_path.parent / f"sent_log_{batch_name}.csv"
    already_sent = load_already_sent(log_path)

    with open(batch_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    queue, skipped = build_queue(rows, already_sent, window)
    if args.limit:
        queue = queue[: args.limit]

    print(f"Queued: {len(queue)}")
    if skipped:
        counts = {}
        for _, reason in skipped:
            counts[reason] = counts.get(reason, 0) + 1
        print(f"Skipped: {len(skipped)}")
        for reason, count in sorted(counts.items(), key=lambda kv: -kv[1]):
            print(f"  {count}x {reason}")

    if not queue:
        # Say when the next one opens, so "0 queued" is never mistaken for a fault.
        zones = {(r.get("timezone") or "").strip()
                 for r in rows if (r.get("send") or "").strip().lower() == "yes"}
        for tz_name in sorted(z for z in zones if z):
            try:
                print(f"  next window for {tz_name}: "
                      f"{next_window_start(tz_name, window).isoformat()}")
            except ValueError:
                pass
        return

    if args.dry_run:
        for i, row in enumerate(queue, 1):
            print(f"[{i}/{len(queue)}] would send to {row['email']} "
                  f"({row.get('company', '')}) - {row['subject']}")
        print("Dry run - nothing sent, nothing logged.")
        return

    sender_name = require_env("SENDER_NAME")
    sender_email = require_env("SENDER_EMAIL")
    sender_token = require_env("SENDER_APP_TOKEN")
    smtp_server = require_env("SMTP_SERVER")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))

    ctx = ssl.create_default_context()
    smtp = smtplib.SMTP(smtp_server, smtp_port, timeout=30)
    smtp.ehlo()
    smtp.starttls(context=ctx)
    smtp.ehlo()
    smtp.login(sender_email, sender_token)
    print(f"Connected as {sender_email}.")

    ok = fail = 0
    for i, row in enumerate(queue, 1):
        print(f"[{i}/{len(queue)}] {row.get('company', ''):<28} {row['email']}")
        try:
            resume_path = Path(row["resume_path"].strip())
            msg = build_message(row, sender_name, sender_email, resume_path)
            smtp.send_message(msg)
            ok += 1
            print(f"  sent with {resume_path.name}")
            log_send(log_path, row, batch_name, "sent")
        except smtplib.SMTPRecipientsRefused as e:
            fail += 1
            print(f"  refused: {e.recipients}")
            log_send(log_path, row, batch_name, "refused", str(e.recipients))
        except Exception as e:
            fail += 1
            print(f"  failed: {type(e).__name__}: {e}")
            log_send(log_path, row, batch_name, "failed", str(e))

        if i < len(queue):
            time_mod.sleep(args.delay)

    smtp.quit()
    print(f"Done. sent={ok} failed={fail}")


if __name__ == "__main__":
    main()
