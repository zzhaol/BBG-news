import json
from datetime import datetime, timezone

import pytest

from pipeline import analysis
from pipeline.clean import Newsletter

L = [Newsletter("g", "Bloomberg Markets <noreply@news.bloomberg.com>", "Fed", datetime(2026, 12, 11, tzinfo=timezone.utc), "x [a](https://e.com/" + "z" * 200 + ")")]


def test_parse_in_code_fence_and_unknown_ids():
    raw = "```json\n" + json.dumps({"letters": [{"id": "N1", "headline": "H", "relevance": 2, "impacts": {"rates": "-1"}},
                                                 {"id": "N9", "headline": "ghost"}]}) + "\n```"
    out = analysis.parse(raw, L)
    assert [c["id"] for c in out["letters"]] == ["N1"]
    c = out["letters"][0]
    assert c["edition"] == "Bloomberg Markets" and c["impacts"]["rates"] == -1 and c["received_hkt"] == "Fri 11 Dec 08:00"
    assert set(out["day"]["impacts"]) == set(analysis.ASSETS)


def test_parse_rejects_garbage():
    with pytest.raises(ValueError):
        analysis.parse("sorry, no", L)
    with pytest.raises(ValueError):
        analysis.parse('{"letters": []}', L)


def test_input_drops_link_refs():
    text = analysis.build_input(None, L, 60000)
    assert "e.com" not in text and "(L1)" not in text and "id=N1" in text
