"""Both directions, the most traded names only, and no option without a contract that really trades."""
import json

import numpy as np
import pandas as pd
import pytest

from stockgpt import contracts as C, funds as F, live, trades as T

DAY = pd.Timestamp("2026-12-16")


def row(strike, volume=100, oi=2000, bid=4.9, ask=5.1):
    mid = (bid + ask) / 2 if bid and ask else 5.0
    return dict(strike=strike, volume=volume, open_interest=oi, bid=bid, ask=ask, mid=mid, spread_pct=(ask - bid) / mid if bid and ask else None)


def chain(calls, expiry="2027-01-15"):
    return dict(expiry=expiry, calls=calls, puts=calls)


def test_the_closest_contract_that_trades_is_used():
    got, why = C.find(chain([row(100, volume=3), row(102), row(103)]), "call", 100, "2027-01-15", DAY)
    assert got["strike"] == 102 and why is None            # 100 is closer but nobody trades it
    for bad in (row(100, volume=3), row(100, oi=40), row(100, bid=4, ask=6), row(100, bid=0, ask=0)):
        got, why = C.find(chain([bad]), "put", 100, "2027-01-15", DAY)
        assert got is None and "thinly traded" in why
    assert "price the rule needs" in C.find(chain([row(120)]), "call", 100, "2027-01-15", DAY)[1]
    assert "expiry date" in C.find(chain([row(100)], "2027-06-18"), "call", 100, "2027-01-15", DAY)[1]
    assert C.find(chain([row(100)], "2026-12-18"), "call", 100, "2028-01-21", DAY)[0] is None     # this week's contract is not a LEAPS


def test_contracts_come_from_market_hours(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "ARTIFACT_DIR", tmp_path)
    ask = lambda ch, at: C.Checker(lambda *a: ch, pd.Timestamp(at), pause=0)("AAA", "call", 100, "2027-01-15", DAY)
    dark, wide, good = chain([row(100, bid=0, ask=0)]), chain([row(100, bid=2, ask=8)]), dict(chain([row(100), row(200)]), spot=100.0)
    assert "could not be checked" in ask(dark, "2026-12-16 13:40")[1] and "could not be checked" in ask(None, "2026-12-16 13:40")[1]
    assert ask(good, "2026-12-16 18:00")[0]["strike"] == 100                       # nothing on file: read live
    calls = []
    rec = lambda at, **k: C.record(pd.Timestamp(at, tz="America/New_York"), lambda t, e, n: calls.append(e) or good, ["AAA"], pause=0, **k)
    assert rec("2026-12-15 14:50") == 0 and rec("2026-12-12 15:20") == 0 and not calls   # too early in the day; a Saturday
    n = rec("2026-12-15 15:20")
    assert n == len(set(calls)) and "2027-01-15" in calls and rec("2026-12-15 15:30") == 0    # once a day
    stored = json.loads((tmp_path / "contract_chains.json").read_text())["AAA|2027-01-15"]
    assert [r["strike"] for r in stored["calls"]] == [100]                         # only strikes a ticket could use
    got, why = ask(wide, "2026-12-15 22:00")                                       # a wide quote after the close changes nothing
    assert got["strike"] == 100 and why is None and got["checked_at"] == "2026-12-15T20:20:00"
    assert "thinly traded" in ask(wide, "2026-12-21 13:40")[1]                     # too old to use


def test_a_listed_contract_sets_the_ticket():
    t = T.ticket(T.PUTS, "AAA", 100.0, 0.03, DAY, (0.5, 0.5), -1, dict(row(101), expiry="2027-01-15"))
    assert t["action"] == "Buy put" and t["strike"] == 101 and t["buy_at"] == 5.0 and t["sell_at"] == 7.5 and t["source"] == "quote"
    assert t["volume"] == 100 and t["open_interest"] == 2000 and t["stock_target"] < 100 < t["stock_stop"]
    v = T.solve_vol(T.price_option(100, 101, 0.1, 0.4, False), 100, 101, 0.1, False)
    assert v == pytest.approx(0.4, abs=1e-6) and T.solve_vol(500, 100, 101, 0.1, True) is None


def test_no_expiry_that_far_returns_nothing(monkeypatch):
    import yfinance as yf

    class Fake:
        options = ("2026-12-18", "2027-01-15")

        def __init__(self, *_):
            pass
    monkeypatch.setattr(yf, "Ticker", Fake)
    live._cache.clear()
    assert live.option_chain("ZZZ", "2028-01-21") is None


def test_share_stop_never_passes_half_the_price():
    s = T.ticket(T.SHARES, "AAA", 100.0, 0.05, DAY, (2.0, 2.5))
    assert s["stop_at"] == 50 and s["risk"] == 50 and s["reward_to_risk"] == pytest.approx(s["reward"] / 50)
    days = pd.bdate_range("2024-01-01", periods=12)
    px = pd.DataFrame([dict(date=d, ticker="A", open=p, high=p, low=p, close=p) for d, p in zip(days, [100, 80, 60, 45, 30, 20, 10, 10, 10, 10, 10, 10])])
    x = T.Strategy("x", "x", "x", 10, "shares", "rule", (1.0,), (5.0,))
    sel = pd.DataFrame(dict(vol=[0.2]), index=pd.MultiIndex.from_tuples([(days[0], "A")], names=["date", "ticker"]))
    res = T.replay(T.Bars(px), x, sel, [(1.0, 5.0), (T.NONE, T.NONE)])["res"]
    assert res[(1.0, 5.0)]["net"][0] == pytest.approx(0.45 - 1 - T.STOCK_COST, abs=1e-6)          # out at the open that jumped past half
    assert res[(T.NONE, T.NONE)]["net"][0] == pytest.approx(0.10 - 1 - T.STOCK_COST, abs=1e-6)    # "no stop" still means none


def _funds(last):
    days = pd.bdate_range("2025-01-01", periods=260)
    base = np.r_[np.linspace(100, 60, 255), 60 * np.cumprod(1 + np.array(last))]
    return days, pd.concat([pd.DataFrame(dict(date=days, ticker=t, open=base, high=base, low=base, close=base * (1 + 1e-4 * (np.arange(260) % 2)), volume=1)) for t in F.NAMES])


def test_index_signals_both_ways_and_no_look_ahead():
    days, px = _funds([-0.01] * 5)
    scan = days[-1] + pd.offsets.BDay(1)
    s = F.signals(px, scan).xs(scan, level="date")
    assert set(s[s["on"]].index) == {"QQQ", "QLD", "TQQQ", "SPY", "SSO", "UPRO"}                   # fell about 5% in a week
    days, px = _funds([0.01] * 5)
    s = F.signals(px, scan).xs(scan, level="date")
    assert set(s[s["on"]].index) == {"PSQ", "QID", "SQQQ", "SH", "SDS", "SPXU"}                    # rose 5% below the 200-day average
    today = px[px["date"] == days[-1]].assign(date=scan, open=1.0, high=1.0, low=1.0, close=1.0)
    pd.testing.assert_frame_equal(F.signals(pd.concat([px, today]), scan).xs(scan, level="date"), s)   # the scan day's own bar is never read


def test_only_the_most_traded_both_halves():
    tk = [f"T{i:03d}" for i in range(120)]
    idx = pd.MultiIndex.from_product([[DAY], tk], names=["date", "ticker"])
    n = np.arange(120)
    ev = pd.DataFrame(dict(liquid=n != 0, log_adv20=10 - n / 100, vol=0.01 + (n % 10) / 100, lt=n / 120, margin=0.1, grp=1.0 + n % 5, sector=[f"S{i % 9}" for i in n]), index=idx)
    top = T.top_stocks(ev)
    assert len(top) == T.TOP_N and "T000" not in top.index.get_level_values("ticker") and "T050" in top.index.get_level_values("ticker")
    from stockgpt.config import SETTINGS
    up, down = T.up_rule(top, SETTINGS.picks, 5), T.down_rule(top, 5)
    assert len(up) == len(down) == 5 and up["steady"].all() and not down["steady"].any()
    assert up["lt"].min() > down["lt"].max() and (up["grp"] == ev["grp"].reindex(up.index)).all()
    assert json.dumps([s.way for s in T.ALL]) and {s.way for s in T.ALL} == {"up", "down", "both"}
