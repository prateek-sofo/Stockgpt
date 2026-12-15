"""The forward test account and the signals shown beside a ticket."""
import json
from datetime import date, datetime, timezone

import pytest

from stockgpt import desk, paper, signals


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


def test_ai_desk_can_only_lower_risk_and_is_scored_against_the_rules(acct, monkeypatch):
    monkeypatch.setattr(desk, "enabled", lambda: True)
    px = {"AAA": 100.0, "BBB": 50.0, "CCC": 600.0, "SPY": 500.0}
    opt = {"AAA": dict(bid=4.9, ask=5.1, last=5.0), "CCC": dict(bid=39.0, ask=41.0, last=40.0)}
    quotes = lambda syms: {s: dict(price=px[s]) for s in syms if s in px}
    oq = lambda sym, exp, strike, right: opt.get(sym)
    seen = []

    def first(brief):                                     # the first meeting passes on one new ticket
        seen.append(brief)
        return dict(model="fake", reports={"risk": dict(view="AAA is in two strategies.", points=[], proposals=[])}, errors={}, cost_usd=0.05,
                    decision=dict(summary="Pass on the AAA call.", week="No week yet.", rejected=[], actions=[
                        dict(action="skip_ticket", position_id=None, ticker="AAA", strategy="swing", new_stop=None, reason="AAA is already held as shares.", confidence="medium"),
                        dict(action="skip_ticket", position_id=None, ticker="NOPE", strategy="swing", new_stop=None, reason="x", confidence="low")]))
    a = paper.step(_desk(), quotes, oq, _at(15), meet=first)
    assert {(p["strategy"], p["ticker"]) for p in a["positions"]} == {("shares", "AAA"), ("shares", "BBB")}
    assert [t["ticker"] for t in seen[0]["new_tickets"]] == ["AAA", "BBB", "AAA", "CCC"] and seen[0]["positions"] == []
    assert len(a["desk"]["actions"]) == 1 and len(a["desk"]["refused"]) == 1               # a ticket that does not exist is refused
    skip = a["shadow"][0]
    assert skip["kind"] == "skip" and skip["qty"] == 3 and skip["desk_price"] == 5.1

    ids = {p["ticker"]: p["id"] for p in a["positions"]}

    def second(brief):                                    # later: close one, raise a stop, and try two things that are not allowed
        act = lambda **k: dict(dict(position_id=None, strategy=None, new_stop=None, reason="r", confidence="high"), **k)
        return dict(model="fake", reports={}, errors={}, cost_usd=0.05, decision=dict(summary="s", week="w", rejected=[], actions=[
            act(action="close", position_id=ids["BBB"], ticker="BBB"),
            act(action="tighten_stop", position_id=ids["AAA"], ticker="AAA", new_stop=90.0),
            act(action="tighten_stop", position_id=ids["AAA"], ticker="AAA", new_stop=20.0),      # lowering a stop
            act(action="buy", ticker="ZZZ")]))
    opt["AAA"] = dict(bid=2.0, ask=2.2, last=2.1)
    a = paper.step(_desk(), quotes, oq, _at(15, 16), meet=second)            # 16:00 UTC on a Tuesday: the market is open
    assert [p["ticker"] for p in a["positions"]] == ["AAA"] and a["positions"][0]["stop"] == 90.0 and a["positions"][0]["rule_stop"] == pytest.approx(60)
    assert a["closed"][0]["ticker"] == "BBB" and "AI desk" in a["closed"][0]["reason"]
    assert len(a["desk"]["actions"]) == 2 and len(a["desk"]["refused"]) == 2

    px["AAA"], px["BBB"] = 85.0, 40.0                                        # AAA falls through the raised stop, BBB keeps falling
    a = paper.step(_desk(), quotes, oq, _at(15, 17), meet=lambda b: dict(model="fake", reports={}, errors={"pm": "x"}, decision=None, cost_usd=0))
    assert not a["positions"] and "raised" in a["closed"][0]["reason"]
    score = paper.view()["desk_score"]
    kinds = {r["kind"]: r for r in score["rows"]}
    assert kinds["close"]["effect"] == pytest.approx((50.0 - 40.0) * 200)     # selling BBB at 50 instead of holding to 40 saved $2,000
    assert kinds["skip"]["effect"] == pytest.approx((5.1 - 2.1) * 3 * 100)    # the skipped call is marked at its midpoint, 2.10
    assert kinds["stop"]["effect"] == 0 and score["decisions"] == 3 and score["spent_usd"] == pytest.approx(0.10)


def test_desk_meeting_calls_four_specialists_then_the_manager():
    calls = []

    class Usage:
        input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens = 1000, 500, 0, 0

    class Resp:
        def __init__(self, parsed, stop="end_turn"):
            self.parsed_output, self.stop_reason, self.usage = parsed, stop, Usage()

    class Messages:
        def parse(self, **k):
            calls.append(k)
            if k["output_format"] is desk.Report:
                if "risk manager" in k["system"]:
                    return Resp(None, "refusal")
                return Resp(desk.Report(view="Nothing to do.", points=[], proposals=[]))
            return Resp(desk.Decision(summary="No action.", week="Flat.", actions=[], rejected=[]))

    client = type("C", (), {"beta": type("B", (), {"messages": Messages()})()})()
    m = desk.meet(dict(positions=[]), client=client)
    assert len(calls) == 5 and all(c["model"] == desk.MODEL and c["fallbacks"] == "default" for c in calls)
    assert set(m["reports"]) == {"quant", "analyst", "trader"} and m["errors"] == {"risk": "the model declined"}
    assert m["decision"]["summary"] == "No action." and "## quant" in calls[-1]["messages"][0]["content"]
    assert m["cost_usd"] == pytest.approx(5 * (1000 * 4 + 500 * 20) / 1e6)


def test_desk_meets_only_when_due(monkeypatch):
    monkeypatch.setattr(desk, "enabled", lambda: True)
    open_ = datetime(2026, 12, 15, 16, tzinfo=timezone.utc)      # Tuesday 11:00 in New York
    shut = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    acct = dict(positions=[1], meetings=[])
    assert desk.due(acct, shut, fresh=True) and not desk.due(acct, shut, fresh=False) and desk.due(acct, open_, fresh=False)
    acct["meetings"] = [dict(time=datetime(2026, 12, 15, 15, 30, tzinfo=timezone.utc).isoformat())]
    assert not desk.due(acct, open_, fresh=False)                 # met half an hour ago
    monkeypatch.setattr(desk, "enabled", lambda: False)
    assert not desk.due(acct, open_, fresh=True)


def test_page_knows_the_desk_runs_in_another_process(acct, monkeypatch):
    quotes = lambda syms: {}
    monkeypatch.setattr(paper, "_now", lambda: _at(15, 16))
    monkeypatch.setattr(desk, "enabled", lambda: False)
    paper.step(_desk(), quotes, lambda *k: None, _at(15))
    assert paper.view()["desk_on"] is False                        # no pass has ever had the key
    monkeypatch.setattr(desk, "enabled", lambda: True)
    paper.step(_desk(), quotes, lambda *k: None, _at(15, 16), meet=lambda b: dict(model="fake", reports={}, errors={}, decision=None, cost_usd=0))
    monkeypatch.setattr(desk, "enabled", lambda: False)            # the web service: no key of its own
    assert paper.view()["desk_on"] is True
    monkeypatch.setattr(paper, "_now", lambda: _at(25))
    assert paper.view()["desk_on"] is False                        # the loop has not run with the key for days
