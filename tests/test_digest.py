from datetime import datetime, timezone

from pipeline import digest
from pipeline.clean import Newsletter

CFG = {"llm": {"max_input_tokens": 5000}, "focus": {"primary": ["US rates"]}}


def nl(body, subj="s"):
    return Newsletter("id", "a@news.bloomberg.com", subj, datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc), body)


def test_cjk_estimate_is_conservative():
    assert digest.estimate_tokens("日" * 1000) >= 1000
    assert digest.estimate_tokens("a" * 1000) < 400


def test_message_order_and_headers():
    msg = digest.build_user_message(datetime(2026, 12, 11, 23, 15, tzinfo=timezone.utc), "MKT", [nl("hello")], CFG)
    assert msg.index("RUN DATE/TIME: Sat 12 Dec 2026 07:15 HKT") < msg.index("MKT") < msg.index("=== a@news.bloomberg.com | s | Sat 12 Dec 06:00 HKT ===")


def test_market_missing_note():
    msg = digest.build_user_message(datetime.now(timezone.utc), None, [nl("x")], CFG)
    assert "market data unavailable today" in msg


def test_proportional_truncation_keeps_every_letter():
    letters = [nl("A" * 40000 + "FOOTER", "one"), nl("日" * 20000 + "末尾", "two")]
    msg = digest.build_user_message(datetime.now(timezone.utc), None, letters, CFG)
    assert "| one |" in msg and "| two |" in msg
    assert "FOOTER" not in msg and "末尾" not in msg  # cut from the end
    assert digest.estimate_tokens(msg) < 6000
