"""The forward test account and the signals shown beside a ticket."""
import json
from datetime import date, datetime, timezone

import pytest

from stockgpt import paper, signals


def _ticket(strategy, ticker, instrument, buy, tgt, stp, exit_by, **k):
    return dict(strategy=strategy, ticker=ticker, name=ticker, instrument=instrument, contract=f"{ticker} {instrument}", per=1 if instrument == "shares" else 100,
                unit="share" if instrument == "shares" else "contract", buy_at=buy, target_pct=tgt, stop_pct=stp, exit_by=exit_by, **k)


def _desk(for_date="2026-12-14", swing_ideas=None):
    rec = dict(avg=0.1, held=50.0)
    return dict(for_date=for_date, strategies=[
        dict(key="shares", label="Shares", passes=True, record=rec, ideas=[_ticket("shares", "AAA", "shares", 100.0, 0.3, 0.4, "2027-12-14"),
                                                                           _ticket("shares", "BBB", "shares", 50.0, 0.3, 0.4, "2027-12-14")]),
        dict(key="swing", label="Swing", passes=True, record=rec, condition=dict(active=True, threshold=-0.03, now=-0.04, text="Only after a pullback."),
             ideas=swing_ideas if swing_ideas is not None else [_ticket("swing", "AAA", "call", 5.0, 1.5, 0.7, "2026-12-28", strike=100, expiry="2027-01-01", implied_vol=0.3),
                                                                 _ticket("swing", "CCC", "call", 40.0, 1.5, 0.7, "2026-12-28", strike=600, expiry="2027-01-01", implied_vol=0.3)]),
        dict(key="day", label="Day trade", passes=False, why_not="It lost money.", record=rec, ideas=[], watch=[_ticket("day", "ZZZ", "call", 1.0, 1.0, 0.5, "2026-12-14")]),
    ])


@pytest.fixture
def acct(tmp_path, monkeypatch):
    for mod in (paper, signals):
        monkeypatch.setattr(mod, "ARTIFACT_DIR", tmp_path)
    return tmp_path


def _at(day, hour=15):
    return datetime(2026, 12, day, hour, tzinfo=timezone.utc)


def test_follows_tickets_and_applies_exits(acct):
    px = {"AAA": 100.0, "BBB": 50.0, "CCC": 600.0, "SPY": 500.0}
    opt = {"AAA": dict(bid=4.9, ask=5.1, last=5.0), "CCC": dict(bid=39.0, ask=41.0, last=40.0)}
    quotes = lambda syms: {s: dict(price=px[s]) for s in syms if s in px}
    oq = lambda sym, exp, strike, right: opt.get(sym)
    a = paper.step(_desk(), quotes, oq, _at(15))
    held = {(p["strategy"], p["ticker"]): p for p in a["positions"]}
    assert set(held) == {("shares", "AAA"), ("shares", "BBB"), ("swing", "AAA")}      # the failed strategy's rows are never bought
    sh = held[("shares", "AAA")]
    assert sh["qty"] == 100 and sh["entry_price"] == 100.0 and sh["target"] == pytest.approx(130) and sh["stop"] == pytest.approx(60)
    sw = held[("swing", "AAA")]
    assert sw["entry_price"] == 5.1 and sw["entry_source"] == "ask" and sw["qty"] == 3      # $2,000 a slot buys 3 contracts at $510
    assert sw["target"] == pytest.approx(12.75) and sw["stop"] == pytest.approx(1.53)
    assert any(e["kind"] == "skip" and "CCC" in e["text"] for e in a["events"])              # one contract costs more than a slot
    assert a["cash"] == pytest.approx(100_000 - 10_000 - 10_000 - (3 * 510 + 3 * paper.FEE))

    paper.step(_desk(), quotes, oq, _at(15, 16))                                             # the same scan day is not bought twice
    assert len(paper.load()["positions"]) == 3

    opt["AAA"] = dict(bid=13.0, ask=13.4, last=13.2)                                         # the call passes its sell price
    px["BBB"] = 29.0                                                                         # the shares fall through their stop
    a = paper.step(_desk("2026-12-15", swing_ideas=[]), quotes, oq, _at(16))
    why = {c["ticker"] + c["strategy"]: c for c in a["closed"]}
    assert why["AAAswing"]["reason"] == "the target was reached" and why["AAAswing"]["exit_price"] == 13.0      # sold at the bid
    assert why["AAAswing"]["pnl"] == pytest.approx(3 * 1300 - 3 * paper.FEE - (3 * 510 + 3 * paper.FEE))
    assert why["BBBshares"]["reason"] == "the stop was reached" and why["BBBshares"]["pnl"] == pytest.approx(200 * (29 - 50))
    assert [(p["strategy"], p["ticker"]) for p in a["positions"]] == [("shares", "AAA"), ("shares", "BBB")]      # the free slot is refilled from the new scan

    v = paper.view()
    assert v["equity"] == pytest.approx(v["cash"] + sum(p["value"] for p in v["positions"]))
    assert v["closed_n"] == 2 and v["wins"] == 1 and v["weeks"][0]["closed"] == 2 and v["weeks"][0]["pnl"] == pytest.approx(v["equity"] - 100_000)
    roles = {n["role"] for n in v["notes"]}
    assert {"quant", "pm"} <= roles and any("closed" in n["text"] for n in v["notes"] if n["role"] == "quant")


def test_exit_date_and_missing_quotes(acct):
    px = {"AAA": 100.0, "BBB": 50.0}
    quotes = lambda syms: {s: dict(price=px[s]) for s in syms if s in px}
    a = paper.step(_desk(), quotes, lambda *k: None, _at(15))                                # no option quote: an estimate, labelled
    sw = next(p for p in a["positions"] if p["strategy"] == "swing")
    assert 0 < sw["entry_price"] < 10 and "estimate" in sw["entry_source"]      # worked out from the stock price, and said so
    a = paper.step(_desk(), lambda syms: {}, lambda *k: None, _at(16))                       # no prices at all: nothing is sold, nothing is invented
    assert len(a["positions"]) == 3 and not a["closed"]
    a = paper.step(_desk(), quotes, lambda *k: None, _at(28))
    c = [x for x in a["closed"] if x["strategy"] == "swing"]
    assert len(c) == 1 and c[0]["reason"] in ("the exit date arrived", "the stop was reached")
    assert paper.view()["started"] and not paper.stale(dict(marked_at=datetime.now(timezone.utc).isoformat()))


def test_signals_from_stored_files(acct):
    (acct / "street").mkdir()
    (acct / "light").mkdir()
    (acct / "street" / "AAA.json").write_text(json.dumps(dict(
        fetched_at="2026-12-15T00:00:00+00:00",
        insiders=dict(buys=2, sells=1, buyers=2, sellers=1, buy_value=900_000, sell_value=100_000, trades=[dict(date="2026-12-01", kind="buy")]),
        analysts=dict(count=20, buy=17, buy_share=0.85, buy_share_3m_ago=0.6, upside=0.22,
                      changes=[dict(date="2026-12-10", firm="Big Bank", to="Buy", was="Hold", action="up", target=120, target_was=100),
                               dict(date="2026-05-01", firm="Old Firm", to="Sell", was="Hold", action="down")]),
        holders=dict(top=[dict(name="Famous Fund", notable="a well known investor", change=0.2, as_of="2026-09-30"), dict(name="Index Fund", change=0.01)]),
        facts=dict(next_earnings="2026-12-18"))))
    (acct / "light" / "A.json").write_text(json.dumps(dict(AAA=dict(summary=dict(points=[dict(tone="bad", text="A regulator opened an inquiry."), dict(tone="info", text="Routine filing.")])))))
    got = signals.for_symbol("aaa", date(2026, 12, 15), top=10)
    text = " | ".join(g["text"] for g in got)
    assert "2 insiders bought $900,000" in text and "Big Bank upgraded it to Buy from Hold" in text and "Old Firm" not in text      # the old downgrade is out of the window
    assert "Famous Fund (a well known investor)" in text and "22% above" in text and "reports earnings on 2026-12-18, 3 days away" in text
    assert "regulator" in text and "Routine" not in text and got[0]["strong"]
    assert signals.for_symbol("NOPE") == [] and signals.checked("AAA").startswith("2026-12-15")
