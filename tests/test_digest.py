from datetime import datetime, timezone

from pipeline import digest
from pipeline.clean import Newsletter

CFG = {"llm": {"max_input_tokens": 5000}, "focus": {"primary": ["US rates"]}}


def nl(body, subj="s"):
    return Newsletter("id", "a@news.bloomberg.com", subj, datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc), body)


def test_cjk_estimate_is_conservative():
    assert digest.estimate_tokens("日" * 1000) >= 1000
    assert digest.estimate_tokens("a" * 1000) <= 501


def test_message_order_and_headers():
    msg, _ = digest.build_user_message(datetime(2026, 12, 11, 23, 15, tzinfo=timezone.utc), "MKT", [nl("hello")], CFG)
    assert msg.index("RUN DATE/TIME: Sat 12 Dec 2026 07:15 HKT") < msg.index("MKT") < msg.index("=== a@news.bloomberg.com | s | Sat 12 Dec 06:00 HKT ===")


def test_market_missing_note():
    msg, _ = digest.build_user_message(datetime.now(timezone.utc), None, [nl("x")], CFG)
    assert "market data unavailable today" in msg


def test_proportional_truncation_keeps_every_letter():
    letters = [nl("A" * 40000 + "FOOTER", "one"), nl("日" * 20000 + "末尾", "two")]
    msg, _ = digest.build_user_message(datetime.now(timezone.utc), None, letters, CFG)
    assert "| one |" in msg and "| two |" in msg
    assert "FOOTER" not in msg and "末尾" not in msg  # cut from the end
    assert digest.estimate_tokens(msg) < 6000


def test_links_shortened_and_expanded():
    long = "https://links.example.com/s/c/" + "x" * 300
    msg, refs = digest.build_user_message(datetime.now(timezone.utc), None, [nl(f"See [Fed split]({long}) and [again]({long})")], CFG)
    assert long not in msg and "[Fed split](L1)" in msg and "[again](L1)" in msg
    out = digest.expand_links("LINKS:\nFed split — L1\nBad — L9\nTLTRO L1x", refs)
    assert f"Fed split — {long}" in out and "Bad — L9" in out and "L1x" in out
