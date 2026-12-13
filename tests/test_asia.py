import pytest

from pipeline import asia, market

EM_ROWS = [
    {"SOLAR_DATE": "2026-12-11 00:00:00", "EMM00588704": 1.1093, "EMM00166462": 1.2646, "EMM00166466": 1.5173, "EMM00166469": 1.9763},
    {"SOLAR_DATE": "2026-12-10 00:00:00", "EMM00588704": 1.1218, "EMM00166462": None, "EMM00166466": 1.5245, "EMM00166469": 1.9953},
]


def test_cgb_parse(monkeypatch):
    monkeypatch.setattr(asia, "eastmoney", lambda *a, **k: EM_ROWS)
    d = asia.fetch_cgb()
    assert d["2026-12-11"][10] == 1.5173 and 5 not in d["2026-12-10"]


def test_em_series_sorted_and_skips_null():
    rows = [{"REPORT_DATE": "2026-11-01 00:00:00", "X": 0.6}, {"REPORT_DATE": "2026-10-01 00:00:00", "X": None}, {"REPORT_DATE": "2026-09-01 00:00:00", "X": "0.4"}]
    assert asia.em_series(rows, "REPORT_DATE", "X") == [("2026-09-01", 0.4), ("2026-11-01", 0.6)]


def test_censtatd_filter_and_helpful_error():
    data = {"dataSet": [
        {"freq": "M", "period": "202608", "sv": "CC_CM_1920", "svDesc": "Year-on-year % change", "figure": 1.2},
        {"freq": "M", "period": "202609", "sv": "CC_CM_1920", "svDesc": "Year-on-year % change", "figure": 1.4},
        {"freq": "M", "period": "202609", "sv": "CC_CM_1920", "svDesc": "Index", "figure": 105.1},
        {"freq": "M3M", "period": "202609", "sv": "UR", "svDesc": "%", "figure": 3.9, "SEX": "F"},
    ]}
    assert asia.parse_censtatd(data, "CC_CM_1920", "Year-on-year % change", "M") == [("2026-08-01", 1.2), ("2026-09-01", 1.4)]
    with pytest.raises(ValueError, match="available"):
        asia.parse_censtatd(data, "UR", "%", "M3M", {"SEX": ""})


def test_ecb_csv():
    text = "KEY,TIME_PERIOD,OBS_VALUE\nx,2026-12-09,3.23\nx,2026-12-08,3.2292\n"
    assert asia.parse_ecb_csv(text) == [("2026-12-08", 3.2292), ("2026-12-09", 3.23)]


def test_hkma_fields_and_spread():
    raw = {"result": {"records": [{"end_of_date": "2026-12-11", "closing_balance": 54065, "twi": 101},
                                  {"end_of_date": "2026-12-10", "closing_balance": "54065", "twi": None}]}}
    f = asia.hkma_fields(raw, ["closing_balance", "twi"])
    assert f["closing_balance"] == [("2026-12-10", 54065.0), ("2026-12-11", 54065.0)] and f["twi"] == [("2026-12-11", 101.0)]
    assert asia.spread([("a", 4.0), ("b", 4.1)], [("b", 1.5)]) == [("b", 4.1 - 1.5)]


def test_monthly_series_hide_weekly_changes(monkeypatch):
    for fn in ("fetch_yahoo", "fetch_fred", "fetch_ust_curve", "fetch_jgb_curve", "fetch_hkma_raw"):
        monkeypatch.setattr(market, fn, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("off")))
    monkeypatch.setattr(asia, "eastmoney", lambda *a, **k: [{"REPORT_DATE": "2026-10-01", "V": 0.7}, {"REPORT_DATE": "2026-11-01", "V": 0.6}])
    cfg = {"market": {"china_macro": [{"key": "cpi", "name": "CPI", "report": "R", "date_field": "REPORT_DATE", "field": "V"}]}}
    d = market.build(cfg)
    s = d["series"]["cn:cpi"]
    assert s["group"] == "chinahk" and s["chg_1d"] == -0.1 and s["chg_1w"] is None
    assert "vs prior" in market.text_block(d)
