import json
from datetime import datetime, timezone

import pytest

import run_daily
from pipeline import crypto, gmail, llm, market, store
from pipeline.clean import Newsletter
from pipeline.llm import LLMResult

PW = "a-long-test-password-123"
CARDS = {"letters": [{"id": "N1", "headline": "Fed split", "summary": "s", "market_effect": "e", "outlook": "o",
                      "relevance": 9, "tone": -1, "impacts": {"rates": 1, "usd": "2", "gold": -5}, "confidence": "High"}],
         "day": {"headline": "h", "outlook": "o", "impacts": {"rates": 1}}}


def note(tmp, date="2026-12-12"):
    return json.loads(crypto.decrypt(json.loads((tmp / "digests" / f"{date}.json").read_text()), PW))


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DIGEST_DIR", tmp_path / "digests")
    monkeypatch.setattr(store, "INDEX", tmp_path / "digests" / "index.json")
    monkeypatch.setattr(store, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(crypto, "ITERATIONS", 1000)
    monkeypatch.setenv("DIGEST_PASSWORD", PW)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")  # no log files
    # Fixed time: 2026-12-12 07:30 HKT
    monkeypatch.setattr(run_daily, "now_utc", lambda: datetime(2026, 12, 11, 23, 30, tzinfo=timezone.utc))
    monkeypatch.setattr(market, "build", lambda cfg: {"series": {}, "curves": {}, "errors": {}})
    monkeypatch.setattr(market, "save", lambda d: None)
    calls = {"llm": 0}

    def fake_llm(cfg, system, user, json_mode=False):
        calls["llm"] += 1
        if json_mode:
            return LLMResult(json.dumps(CARDS), "m", "gemini", 10, 5)
        return LLMResult("FI WRAP — test digest 長期金利", "m", "gemini", 100, 50)

    monkeypatch.setattr(llm, "generate", fake_llm)
    monkeypatch.setattr("pipeline.digest.generate", fake_llm)
    monkeypatch.setattr("pipeline.analysis.generate", fake_llm)
    letters = [Newsletter("g1", "a@news.bloomberg.com", "s", datetime(2026, 12, 11, 20, tzinfo=timezone.utc), "body")]
    monkeypatch.setattr(gmail, "fetch_newsletters", lambda cfg, start, end=None: letters)
    return tmp_path, calls, letters


def status(tmp):
    return json.loads((tmp / "status.json").read_text())


def test_success_then_idempotent(env):
    tmp, calls, _ = env
    assert run_daily.main([]) == 0
    n = note(tmp)
    assert n["v"] == 2 and n["note"].startswith("FI WRAP")
    card = n["analysis"]["letters"][0]
    assert card["relevance"] == 3 and card["impacts"]["usd"] == 2 and card["impacts"]["gold"] == -2 and card["impacts"]["oil"] == 0
    assert card["edition"] == "a@news.bloomberg.com" and card["confidence"] == "high"
    idx = json.loads((tmp / "digests" / "index.json").read_text())
    assert idx[0]["date"] == "2026-12-12" and idx[0]["kind"] == "digest" and idx[0]["newsletters"] == 1
    assert status(tmp)["last_run"]["status"] == "ok"
    assert run_daily.main([]) == 0  # second run: no new digest, no LLM call
    assert calls["llm"] == 2 and len(idx) == 1 and idx[0]["cards"] == 1


def test_not_due_before_0715(env, monkeypatch):
    tmp, calls, _ = env
    monkeypatch.setattr(run_daily, "now_utc", lambda: datetime(2026, 12, 11, 23, 0, tzinfo=timezone.utc))  # 07:00 HKT
    assert run_daily.main([]) == 0 and calls["llm"] == 0
    assert not (tmp / "digests").exists()


def test_empty_inbox_publishes_notice(env, monkeypatch):
    tmp, calls, _ = env
    monkeypatch.setattr(gmail, "fetch_newsletters", lambda cfg, start, end=None: [])
    monkeypatch.setattr(run_daily, "now_utc", lambda: datetime(2026, 12, 10, 23, 30, tzinfo=timezone.utc))  # Fri 07:30 HKT
    assert run_daily.main([]) == 0 and calls["llm"] == 0
    assert "No newsletters received" in note(tmp, "2026-12-11")["note"]
    assert status(tmp)["last_run"]["status"] == "warning"


def test_failure_recorded_and_retry_limit(env, monkeypatch):
    tmp, calls, _ = env

    def bad(*a, **k):
        raise gmail.GmailAuthError(gmail.REAUTH_HELP)

    monkeypatch.setattr(gmail, "fetch_newsletters", bad)
    for _ in range(3):
        assert run_daily.main([]) == 1
    st = status(tmp)
    assert st["last_run"]["stage_failed"] == "ingest" and "Re-authorize" in st["last_run"]["error_text"]
    assert st["attempts"]["2026-12-12"] == 3
    assert run_daily.main([]) == 0  # limit reached: stop retrying
    assert len(status(tmp)["runs"]) == 3


def test_missing_password_fails_before_llm(env, monkeypatch):
    tmp, calls, _ = env
    monkeypatch.delenv("DIGEST_PASSWORD")
    assert run_daily.main([]) == 1
    assert status(tmp)["last_run"]["stage_failed"] == "preflight" and calls["llm"] == 0


def test_secret_redacted_in_status(env, monkeypatch):
    tmp, calls, _ = env
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSECRETSECRET")

    def bad(*a, **k):
        raise RuntimeError("bad key AIzaSECRETSECRET")

    monkeypatch.setattr("pipeline.digest.generate", bad)
    monkeypatch.setattr("pipeline.analysis.generate", bad)
    assert run_daily.main([]) == 1
    assert "AIzaSECRETSECRET" not in (tmp / "status.json").read_text()


def test_dry_run_refused_in_actions(env):
    assert run_daily.main(["--dry-run"]) == 2


def test_cards_failure_still_publishes_note(env, monkeypatch):
    tmp, calls, _ = env

    def bad(*a, **k):
        raise RuntimeError("json broke")

    monkeypatch.setattr("pipeline.analysis.generate", bad)
    assert run_daily.main([]) == 0
    n = note(tmp)
    assert n["note"].startswith("FI WRAP") and n["analysis"] is None and "json broke" in n["analysis_error"]
    assert status(tmp)["last_run"]["status"] == "warning"


def test_weekend_notice_is_not_a_warning(env, monkeypatch):
    tmp, calls, _ = env
    monkeypatch.setattr(gmail, "fetch_newsletters", lambda cfg, start, end=None: [])
    monkeypatch.setattr(run_daily, "now_utc", lambda: datetime(2026, 12, 13, 0, 30, tzinfo=timezone.utc))  # Sun 08:30 HKT
    assert run_daily.main([]) == 0
    assert status(tmp)["last_run"]["status"] == "ok"


def test_forced_rerun_keeps_original_window(env, monkeypatch):
    tmp, calls, _ = env
    starts = []

    def fetch(cfg, start, end=None):
        starts.append(start)
        return [Newsletter("g1", "a@news.bloomberg.com", "s", datetime(2026, 12, 11, 20, tzinfo=timezone.utc), "body")]

    monkeypatch.setattr(gmail, "fetch_newsletters", fetch)
    assert run_daily.main([]) == 0
    monkeypatch.setattr(run_daily, "now_utc", lambda: datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc))  # same HKT day, later
    assert run_daily.main(["--force"]) == 0
    assert starts[0] == starts[1]
