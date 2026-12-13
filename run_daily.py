#!/usr/bin/env python3
"""Daily digest orchestrator: preflight -> ingest -> enrich -> digest -> publish.

Runs in GitHub Actions. Writes only encrypted digests and a run log (no
newsletter text) under site/data/. Exit 0 = digest published (or nothing to
do); exit 1 = failure (shown on the dashboard and as a failed workflow run,
which GitHub emails to the repo owner).

  python run_daily.py              # normal run (skips if not due or done)
  python run_daily.py --force      # run now, even before 07:15 HKT / if done
  python run_daily.py --date 2026-12-10 --force   # rebuild a past day from Gmail
  python run_daily.py --dry-run    # local only: print digest, write nothing
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import traceback
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path

os.environ["TZ"] = "Asia/Hong_Kong"  # explicit, never rely on host timezone
if hasattr(time, "tzset"):
    time.tzset()

import json

from pipeline import analysis, crypto, digest, gmail, market, rag, store  # noqa: E402
from pipeline.config import HKT, ROOT, digest_due, hkt_date, load_config, lookback_start, now_utc, redact, secret  # noqa: E402

log = logging.getLogger("run_daily")


def setup_logging(run_date: str) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if not os.environ.get("GITHUB_ACTIONS"):
        logs = ROOT / "logs"
        logs.mkdir(exist_ok=True)
        handlers.append(logging.FileHandler(logs / f"{run_date}.log", encoding="utf-8"))
        cutoff = time.time() - 90 * 86400
        for f in logs.glob("*.log"):
            if f.stat().st_mtime < cutoff:
                f.unlink()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers, force=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="HKT date YYYY-MM-DD to build (default: today HKT)")
    ap.add_argument("--force", action="store_true", help="ignore time-of-day, existing digest and retry limit")
    ap.add_argument("--dry-run", action="store_true", help="print the digest to stdout; write no files")
    args = ap.parse_args(argv)

    cfg = load_config()
    now = now_utc()
    run_date = args.date or hkt_date(now)
    setup_logging(run_date)

    if args.dry_run and os.environ.get("GITHUB_ACTIONS"):
        log.error("--dry-run prints newsletter-derived text. Do not use it in GitHub Actions (logs are public).")
        return 2

    status = store.load_status()
    attempts = status.setdefault("attempts", {})

    if not args.force:
        if store.digest_exists(run_date):
            log.info("Digest for %s already published. Nothing to do.", run_date)
            return 0
        if not digest_due(now, cfg.get("digest_time_hkt", "07:15")):
            log.info("Not due yet (before %s HKT). Nothing to do.", cfg.get("digest_time_hkt"))
            return 0
        if attempts.get(run_date, 0) >= cfg.get("max_digest_attempts_per_day", 3):
            log.error("Digest for %s failed %d times today. Not retrying. See dashboard > Pipeline.", run_date, attempts[run_date])
            return 0

    # Window: from last success (or 26 h) to now. For --date: the 24 h before that day's digest time.
    if args.date:
        hh, mm = (int(x) for x in cfg.get("digest_time_hkt", "07:15").split(":"))
        end = datetime.combine(datetime.fromisoformat(args.date).date(), dtime(hh, mm), HKT).astimezone(timezone.utc)
        start = end - timedelta(hours=cfg["gmail"].get("first_run_lookback_hours", 26))
        run_at = end
    else:
        end, run_at = None, now
        start = lookback_start(status.get("last_success_utc"), now, cfg["gmail"].get("first_run_lookback_hours", 26))
        # Forced rebuild of today's note: keep the original window, so the new note
        # includes every letter of the first one (not only letters since that run).
        prev = store.index_entry(run_date) if args.force else None
        if prev and prev.get("window_start_utc"):
            start = datetime.fromisoformat(prev["window_start_utc"])

    run = {"run_date": run_date, "started_at": now.isoformat(timespec="seconds"), "status": "running",
           "stage_failed": None, "error_text": None, "newsletters_ingested": 0, "input_tokens": 0,
           "output_tokens": 0, "model": None, "timings_s": {}, "trigger": os.environ.get("GITHUB_EVENT_NAME", "local")}
    stage = "preflight"
    t0 = time.monotonic()

    def done_stage(name: str) -> None:
        nonlocal t0
        run["timings_s"][name] = round(time.monotonic() - t0, 1)
        t0 = time.monotonic()

    try:
        # Fail early (before using LLM quota) if a secret is missing.
        password = secret("DIGEST_PASSWORD") if not args.dry_run else None
        if password and len(password) < crypto.MIN_PASSWORD_LEN:
            raise ValueError(f"DIGEST_PASSWORD is too short (min {crypto.MIN_PASSWORD_LEN} characters)")
        done_stage(stage)

        stage = "ingest"
        letters = gmail.fetch_newsletters(cfg, start, end)
        run["newsletters_ingested"] = len(letters)
        done_stage(stage)

        cards, cards_error = None, None
        if not letters:
            text, kind = digest.empty_notice(run_at, start), "notice"
            log.warning("No newsletters in window. Publishing a notice.")
        else:
            stage = "enrich"
            block = None
            try:  # best-effort: never blocks the run
                mdata = market.build(cfg)
                block = market.text_block(mdata)
                if not args.dry_run:
                    market.save(mdata)
            except Exception as exc:
                log.warning("market data failed, continuing without it: %s", exc)
            done_stage(stage)

            stage = "retrieve"
            rcfg = cfg.get("rag", {})
            history = None
            if rcfg.get("enabled", True):
                history = rag.retrieve_for(digest.retrieval_query(letters), password, run_date,
                                           rcfg.get("days", 30), rcfg.get("top_k", 8))
            run["rag_hits"] = history.count("\n- [") + 1 if history else 0
            done_stage(stage)

            stage = "digest"
            result, est = digest.make_digest(cfg, run_at, block, letters, history)
            run.update(model=f"{result.provider}/{result.model}", input_tokens=result.input_tokens or est, output_tokens=result.output_tokens)
            text, kind = result.text, "digest"
            done_stage(stage)

            stage = "analysis"
            try:  # best-effort: the note is published even if the cards fail
                cards, a_in, a_out = analysis.analyze(cfg, block, letters, history)
                run["input_tokens"] += a_in
                run["output_tokens"] += a_out
            except Exception as exc:
                cards_error = redact(f"{type(exc).__name__}: {exc}")[:300]
                log.warning("analysis failed, publishing note without cards: %s", cards_error)
            done_stage(stage)

        stage = "publish"
        if args.dry_run:
            print("\n" + "=" * 70 + "\n" + text + "\n" + "=" * 70)
            print(json.dumps(cards, ensure_ascii=False, indent=1) if cards else f"(no cards: {cards_error})")
            log.info("Dry run: nothing written.")
            return 0
        payload = json.dumps({"v": 2, "note": text, "analysis": cards, "analysis_error": cards_error}, ensure_ascii=False)
        blob = crypto.encrypt(payload, password)
        store.save_digest(run_date, blob, {
            "kind": kind, "newsletters": run["newsletters_ingested"], "model": run["model"],
            "window_start_utc": start.isoformat(timespec="seconds"),
            "input_tokens": run["input_tokens"], "output_tokens": run["output_tokens"],
            "cards": len(cards["letters"]) if cards else 0,
            "created_utc": now_utc().isoformat(timespec="seconds"),
        })
        done_stage(stage)
        run["status"] = "ok" if kind == "digest" and not cards_error else "warning"
        if kind == "notice":
            weekend = run_at.astimezone(HKT).weekday() >= 5  # Sat/Sun HKT: few or no letters is normal
            run["status"] = "ok" if weekend else "warning"
            run["error_text"] = ("No newsletters in window (normal at weekends)." if weekend
                                 else "No newsletters received in window. Check Gmail label/filter.")
        elif cards_error:
            run["error_text"] = "Note OK; newsletter cards failed: " + cards_error
        if not args.date:
            status["last_success_utc"] = now.isoformat(timespec="seconds")
        code = 0
    except Exception as exc:
        log.error("FAILED at stage %s: %s", stage, redact(str(exc)))
        log.debug(traceback.format_exc())
        run.update(status="failed", stage_failed=stage, error_text=redact(f"{type(exc).__name__}: {exc}")[:600])
        attempts[run_date] = attempts.get(run_date, 0) + 1
        code = 1
    finally:
        if not args.dry_run:
            run["finished_at"] = now_utc().isoformat(timespec="seconds")
            status.setdefault("runs", []).append(run)
            status["last_run"] = run
            store.save_status(status)

    if code:
        # Loud, so the failed workflow run and its email show the reason.
        print(f"::error title=Digest failed at {run['stage_failed']}::{run['error_text']}")
    return code


if __name__ == "__main__":
    sys.exit(main())
