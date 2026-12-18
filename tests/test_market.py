from pipeline import market

UST_CSV = """Date,"1 Mo","2 Mo","3 Mo","6 Mo","1 Yr","2 Yr","5 Yr","10 Yr","30 Yr"
12/11/2026,4.30,4.28,4.25,4.10,3.95,3.80,3.90,4.15,4.60
12/04/2026,4.31,4.29,4.26,4.12,3.99,3.86,3.95,4.20,4.62
11/10/2026,4.35,4.33,4.30,4.20,4.05,3.95,4.00,4.25,4.70
"""

JGB_CSV = """Interest Rate (Japanese Government Bonds),,,
Date,1Y,2Y,10Y,30Y,40Y
2026/12/10,0.60,0.80,1.10,2.50,-
2026/12/9,0.61,0.81,1.08,2.48,2.80
"""


def test_ust_curve_parse_and_view():
    daily = market.parse_curve_csv(UST_CSV, "%m/%d/%Y")
    assert daily["2026-12-11"][10] == 4.15 and daily["2026-12-11"][round(1 / 12, 4)] == 4.30
    v = market.curve_view(daily)
    assert v["date"] == "2026-12-11" and len(v["lines"]) == 3
    assert v["lines"][1]["label"].startswith("1w ago (2026-12-04)")


def test_jgb_parse_skips_dash():
    daily = market.parse_curve_csv(JGB_CSV, "%Y/%m/%d")
    assert daily["2026-12-10"] == {1: 0.60, 2: 0.80, 10: 1.10, 30: 2.50}
    assert daily["2026-12-09"][40] == 2.80


def test_fred_csv():
    h = market.parse_fred_csv("observation_date,DGS10\n2026-12-09,4.10\n2026-12-10,.\n2026-12-11,4.15\n")
    assert h == [("2026-12-09", 4.10), ("2026-12-11", 4.15)]


def test_summarize_units():
    hist = [("2026-11-10", 4.00), ("2026-12-04", 4.10), ("2026-12-10", 4.20), ("2026-12-11", 4.15)]
    s = market.summarize(hist, "yield")
    assert s["chg_1d"] == -5.0 and s["chg_1w"] == 5.0 and s["chg_1m"] == 15.0
    p = market.summarize([("2026-12-10", 100.0), ("2026-12-11", 101.0)], "price")
    assert p["chg_1d"] == 1.0


def test_yoy():
    h = [("2025-11-01", 100.0), ("2026-11-01", 103.0)]
    assert market.yoy(h) == [("2026-11-01", 3.0000000000000027)] or round(market.yoy(h)[0][1], 6) == 3.0


def test_hkma_parse():
    data = {"result": {"records": [{"end_of_date": "2026-12-11", "hibor_overnight": 3.1, "hibor_fixing_1m": "3.5", "hibor_fixing_3m": 3.8, "other": 1}]}}
    assert market.parse_hkma(data) == {"2026-12-11": {"O/N": 3.1, "1M": 3.5, "3M": 3.8}}


def test_build_survives_all_sources_failing(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("down api_key=SECRET123")

    for fn in ("fetch_yahoo", "fetch_fred", "fetch_ust_curve", "fetch_jgb_curve", "fetch_hkma_raw"):
        monkeypatch.setattr(market, fn, boom)
    from pipeline import asia
    for fn in ("eastmoney", "fetch_censtatd", "fetch_ecb_10y"):
        monkeypatch.setattr(asia, fn, boom)
    from pipeline import energy
    for fn in ("fetch_de_dayahead", "fetch_agsi"):
        monkeypatch.setattr(energy, fn, boom)
    monkeypatch.setenv("AGSI_API_KEY", "SECRET123")
    cfg = {"market": {"yahoo": [{"symbol": "X", "name": "x", "group": "fi", "unit": "price"}],
                      "fred": [{"id": "A", "name": "a", "group": "fi", "unit": "yield"}],
                      "ust_curve": True, "jgb_curve": True, "hkma_hibor": True}}
    d = market.build(cfg)
    assert d["series"] == {} and set(d["errors"]) == {"yahoo", "fred", "ust_curve", "jgb_curve", "hkma_hibor", "energy_power", "energy_storage"}
    assert d["energy"]["risk"]["score"] == 0 and len(d["energy"]["risk"]["missing"]) == 5
    assert "SECRET123" not in str(d["errors"])
    assert market.text_block(d) is None


def test_fred_stops_after_two_timeouts(monkeypatch):
    import requests

    calls = []

    def slow(series_id, start):
        calls.append(series_id)
        raise requests.Timeout("slow")

    monkeypatch.setattr(market, "fetch_fred", slow)
    cfg = {"market": {"fred": [{"id": c, "name": c, "group": "fi", "unit": "yield"} for c in "ABCDE"]}}
    d = market.build(cfg)
    assert calls == ["A", "B"] and "E (skipped)" in d["errors"]["fred"]
