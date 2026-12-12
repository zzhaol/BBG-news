import json
from datetime import date, datetime, timezone

import pytest

import run_weekly
from pipeline import crypto, rag, store, weekly
from pipeline.llm import LLMResult

PW = "a-long-test-password-123"
REPORT = {"headline": "Fed repricing lifts front end", "summary": "s", "themes": [{"title": "t", "detail": "d", "markets": ["rates"], "direction": "up"}],
          "regions": {"us": "u", "china_hk": "c", "japan": "j"}, "what_moved": [{"market": "UST 2y", "move": "+12bp", "why": "w"}],
          "calls_review": "r", "next_week": [{"when": "Tue", "event": "CPI", "why": "w"}], "risks": ["x"]}


def test_week_of_and_due():
    assert weekly.week_of(date(2026, 12, 12)) == ("2026-W50", date(2026, 12, 7), date(2026, 12, 13))
    sat_0830 = datetime(2026, 12, 12, 0, 30, tzinfo=timezone.utc)  # 08:30 HKT Sat
    sat_0930 = datetime(2026, 12, 12, 1, 30, tzinfo=timezone.utc)
    fri = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    sun = datetime(2026, 12, 13, 1, 0, tzinfo=timezone.utc)
    assert not weekly.due(sat_0830, "Sat", "09:00") and weekly.due(sat_0930, "Sat", "09:00")
    assert not weekly.due(fri, "Sat", "09:00") and weekly.due(sun, "Sat", "09:00")


def test_parse_rejects_bad():
    with pytest.raises(ValueError):
        weekly.parse("nope")
    with pytest.raises(ValueError):
        weekly.parse('{"headline": ""}')
    out = weekly.parse(json.dumps(REPORT))
    assert out["regions"]["europe"] == "" and out["next_week"][0]["event"] == "CPI"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DIGEST_DIR", tmp_path / "digests")
    monkeypatch.setattr(store, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(store, "INDEX", tmp_path / "digests" / "index.json")
    monkeypatch.setattr(weekly, "DIGEST_DIR", tmp_path / "digests")
    monkeypatch.setattr(weekly, "WEEKLY_DIR", tmp_path / "weekly")
    monkeypatch.setattr(weekly, "INDEX", tmp_path / "weekly" / "index.json")
    monkeypatch.setattr(run_weekly, "SITE_DATA", tmp_path)
    monkeypatch.setattr(crypto, "ITERATIONS", 1000)
    monkeypatch.setenv("DIGEST_PASSWORD", PW)
    monkeypatch.setattr(run_weekly, "now_utc", lambda: datetime(2026, 12, 12, 2, 0, tzinfo=timezone.utc))  # Sat 10:00 HKT
    (tmp_path / "market.json").write_text(json.dumps({"series": {"ust:2y": {"name": "UST 2y", "unit": "yield", "last": 4.7, "chg_1w": 12.0, "last_date": "2026-12-11"}}}))
    note = {"v": 2, "note": "FI WRAP\nTHEME OF THE DAY: Fed repricing.\nLINKS:\nhttp://x", "analysis": {"letters": [
        {"headline": "Wages hot", "market_effect": "front end up", "outlook": "CPI", "relevance": 3}]}}
    store.save_digest("2026-12-10", crypto.encrypt(json.dumps(note), PW, iterations=1000), {"kind": "digest"})
    seen = {}

    def fake(cfg, system, user, json_mode=False):
        seen["user"] = user
        return LLMResult(json.dumps(REPORT), "m", "gemini", 10, 5)

    monkeypatch.setattr(weekly, "generate", fake)
    return tmp_path, seen


def test_weekly_end_to_end_and_idempotent(env):
    tmp, seen = env
    assert run_weekly.main([]) == 0
    assert "UST 2y" in seen["user"] and "+12.0bp" in seen["user"] and "Wages hot" in seen["user"]
    assert "http://x" not in seen["user"]  # links dropped
    blob = json.loads((tmp / "weekly" / "2026-W50.json").read_text())
    p = json.loads(crypto.decrypt(blob, PW))
    assert p["report"]["headline"].startswith("Fed") and p["moves"][0]["chg_1w"] == 12.0
    idx = json.loads((tmp / "weekly" / "index.json").read_text())
    assert idx[0]["week"] == "2026-W50" and idx[0]["notes_used"] == 1
    seen.clear()
    assert run_weekly.main([]) == 0 and not seen  # already done


def test_rag_finds_related_past_card(env):
    tmp, _ = env
    docs = rag.load_archive(PW, "2026-12-12", days=5)
    hits = rag.BM25(docs).search("wages hot again, front end", k=3)
    assert hits and hits[0][1].title == "Wages hot"
    assert "Wages hot" in rag.context_block(hits)
    assert rag.retrieve_for("x", None, "2026-12-12") is None
