import json
from datetime import date, datetime, timedelta, timezone

from pipeline import energy, energy_note


def test_energy_charts_daily_base_average():
    start = datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc)  # 00:00 Berlin on 15 Dec
    ts = [int((start + timedelta(minutes=15 * i)).timestamp()) for i in range(96 + 10)]
    px = [100.0] * 96 + [50.0] * 10  # 10 quarter-hours of next day = partial day, dropped
    out = energy.parse_energy_charts({"unix_seconds": ts, "price": px})
    assert out == [("2026-12-15", 100.0)]


def test_agsi_parse_skips_bad_rows():
    rows = [{"gasDayStart": "2026-12-15", "full": "71.2"}, {"gasDayStart": "2026-12-14", "full": "-"}, {"gasDayStart": "2026-12-13", "full": 72}]
    assert energy.parse_agsi(rows) == [("2026-12-13", 72.0), ("2026-12-15", 71.2)]


def test_spark_spread_uses_last_known_gas_and_carbon():
    power = [("2026-12-14", 120.0), ("2026-12-15", 100.0)]  # 15th: no gas price that day (holiday)
    gas = [("2026-12-14", 40.0)]
    carbon = [("2026-12-14", 80.0)]
    assert energy.spark_spread(power, gas, carbon) == [("2026-12-14", 8.0), ("2026-12-15", -12.0)]
    assert energy.gen_cost(gas, carbon) == [("2026-12-14", 112.0)]


def test_realized_vol_flat_is_zero_and_length():
    hist = [((date(2026, 1, 1) + timedelta(days=i)).isoformat(), 50.0 * (1.01 if i % 2 else 1.0)) for i in range(40)]
    vol = energy.realized_vol(hist)
    assert len(vol) == 39 - 30 + 1 and vol[-1][1] > 0
    assert energy.realized_vol([(f"2026-01-{i + 1:02d}", 10.0) for i in range(31)])[-1][1] == 0.0


def _storage(years):
    out = []
    for y in years:
        d = date(y, 1, 1)
        while d.year == y and d <= date(2026, 12, 15):
            out.append((d.isoformat(), 50.0 + (y - 2020)))
            d += timedelta(days=1)
    return out


def test_seasonal_and_deviation():
    st = _storage(range(2020, 2027))
    s = energy.seasonal(st)
    assert s["year"] == 2026 and "2026-02-29" not in s["dates"]
    i = s["dates"].index("2026-12-15")
    assert s["current"][i] == 56.0 and s["avg"][i] == 53.0 and s["min"][i] == 51.0 and s["max"][i] == 55.0
    assert s["current"][s["dates"].index("2026-12-31")] is None  # future days have no value
    dev = dict(energy.deviation(st))
    assert dev["2026-12-15"] == 3.0


def test_risk_score_levels_and_missing():
    ttf = [(f"2026-12-{i:02d}", 30.0 + i) for i in range(1, 16)]  # last is the 1y high
    vol = [("2026-12-15", 60.0)]
    dev = [("2026-12-15", -12.0)]
    eua = [("2026-11-15", 70.0), ("2026-12-15", 80.0)]
    spark = [("2026-12-15", -5.0)]
    r = energy.risk_score(ttf, vol, dev, eua, spark)
    assert r["score"] == 10 and r["level"] == "CRITICAL" and not r["missing"]
    r2 = energy.risk_score(ttf, [], [], [], [])
    assert r2["score"] == 2 and r2["level"] == "LOW" and set(r2["missing"]) == {"Gas volatility", "Gas storage", "Carbon", "Spark spread"}


def test_energy_note_parse_and_due():
    raw = json.dumps({"headline": "Gas firm", "overview": "x", "drivers": [{"name": "Storage", "text": "low"}], "risk": "r",
                      "view": {"market": "TTF", "direction": "BULLISH", "conviction": "very"}, "watch": ["a", "b"]})
    n = energy_note.parse("```json\n" + raw + "\n```")
    assert n["view"]["direction"] == "bullish" and n["view"]["conviction"] == "low" and n["drivers"][0]["name"] == "Storage"
    cfg = {"time_hkt": "07:30", "weekdays_only": True}
    assert energy_note.due(datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc), cfg)        # Tue 08:00 HKT
    assert not energy_note.due(datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc), cfg)   # Tue 07:00 HKT
    assert not energy_note.due(datetime(2026, 12, 19, 3, 0, tzinfo=timezone.utc), cfg)    # Sat


def test_inputs_text_marks_missing():
    market = {"series": {"y:TTF=F": {"name": "TTF", "last": 40.0, "last_date": "2026-12-15", "unit": "price", "chg_1d": 1.0}},
              "energy": {"risk": energy.risk_score([("2026-12-15", 40.0)], [], [], [], [])}}
    text, facts = energy_note.inputs_text(market)
    assert "en:storage: missing" in text and "RISK SCORE" in text and facts["y:TTF=F"]["last"] == 40.0


def test_power_cache_full_then_incremental(monkeypatch, tmp_path):
    calls = []

    def fake(s, e):
        calls.append((s, e))
        out, d = [], s
        while d <= e:
            out.append((d.isoformat(), 100.0))
            d += timedelta(days=1)
        return out

    monkeypatch.setattr(energy, "_ec_get", fake)
    monkeypatch.setattr(energy, "POWER_CACHE", tmp_path / "power.json")
    monkeypatch.setattr(energy.time, "sleep", lambda s: None)
    now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
    start, end = date(2025, 11, 13), date(2026, 12, 19)
    h = energy.fetch_de_dayahead(start, end, now)
    assert h[0][0] == "2025-11-13" and len(calls) == 4
    calls.clear()
    assert energy.fetch_de_dayahead(start, end, now + timedelta(hours=1)) == h and calls == []      # fresh cache: no request
    energy.fetch_de_dayahead(start, end, now + timedelta(hours=4))
    assert len(calls) == 1 and calls[0][0] == date(2026, 12, 9)                                      # only the last 10 days


def test_run_energy_stores_note_encrypted(monkeypatch, tmp_path):
    import run_energy
    from pipeline import crypto
    monkeypatch.setattr(energy_note, "NOTES", tmp_path / "notes.json")
    monkeypatch.setattr(run_energy, "SITE_DATA", tmp_path)
    (tmp_path / "market.json").write_text("{}")
    monkeypatch.setenv("DIGEST_PASSWORD", "a-long-test-password-123")
    monkeypatch.setattr(energy_note, "build", lambda cfg, m: ({"headline": "SECRET VIEW"}, {"model": "m", "input_tokens": 1, "output_tokens": 2, "inputs": {}}))
    monkeypatch.setattr(crypto, "ITERATIONS", 1000)
    monkeypatch.setattr("sys.argv", ["run_energy.py", "--force"])
    assert run_energy.main() == 0
    raw = (tmp_path / "notes.json").read_text()
    assert "SECRET VIEW" not in raw
    entry = json.loads(raw)[0]
    assert "note" not in entry and json.loads(crypto.decrypt(entry["blob"], "a-long-test-password-123"))["headline"] == "SECRET VIEW"
