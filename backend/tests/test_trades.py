"""Trade tickets: expiry dates, the replay of a target and a stop on daily bars, the test a rule must pass,
and the routes that serve the result."""
import json
import math

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stockgpt import api, security, trades as T


def test_expiry_dates():
    mon = pd.Timestamp("2026-12-14")                       # a Monday
    assert T.expiry(mon, 3, "weekly") == pd.Timestamp("2026-12-18")
    assert T.expiry(pd.Timestamp("2026-12-17"), 3, "weekly") == pd.Timestamp("2026-12-25")   # Thursday: this Friday is too close
    assert T.expiry(mon, 8, "weekly") == pd.Timestamp("2026-12-25")
    m = T.expiry(mon, 66, "monthly")
    assert m == pd.Timestamp("2027-03-19") and m.weekday() == 4 and 15 <= m.day <= 21
    leap = T.expiry(mon, 270, "leaps")
    assert leap == pd.Timestamp("2028-01-21") and leap.month in (1, 6)
    assert T.sessions_to(mon, pd.Timestamp("2026-12-18")) == 5


def test_option_price_and_levels():
    c = T.price_option(100, 100, 0.25, 0.3)
    p = T.price_option(100, 100, 0.25, 0.3, call=False)
    assert c - p == pytest.approx(100 - 100 * math.exp(-T.RATE * 0.25), abs=1e-9)      # put-call parity
    assert float(T.bs_call(np.array([100.0]), 100, np.array([0.25]), np.array([0.3]))[0]) == pytest.approx(c, rel=1e-6)
    assert T.price_option(120, 100, 0, 0.3) == pytest.approx(20, abs=0.01)             # at expiry: what it is worth if used
    assert T.strike_near(169.13 * 0.97) == 165 and T.strike_near(36.6) == 37 and T.strike_near(12.2) == 12.0


def test_exits_stop_first_and_gaps():
    #            a quiet row | target and stop the same day | gap down through the stop | gap up through the target | target on day 2
    vo = np.array([[1.0, 1.0], [1.0, 1.0], [1.0, 0.6], [1.0, 1.5], [1.0, 1.05]])
    vh = np.array([[1.1, 1.1], [1.3, 1.0], [1.0, 0.7], [1.1, 1.6], [1.1, 1.25]])
    vl = np.array([[0.9, 0.9], [0.7, 1.0], [0.9, 0.5], [0.9, 0.7], [0.9, 1.0]])
    vc = np.array([[1.05], [1.0], [0.6], [1.5], [1.2]])
    got, why, when = T.exits(vo, vh, vl, vc, np.full(5, 1.2), np.full(5, 0.8))
    assert list(why) == [0, 2, 2, 1, 1]
    assert got == pytest.approx([1.05, 0.8, 0.6, 1.5, 1.2])   # the stop wins a tie; a gap fills at the open, not at the level
    assert list(when) == [1, 0, 1, 1, 1]
    got, why, _ = T.exits(vo, vh, vl, vc, np.full(5, np.inf), np.full(5, -np.inf))
    assert list(why) == [0] * 5 and got == pytest.approx(vc[:, 0])


def _bars(paths: dict[str, list[float]]) -> pd.DataFrame:
    days = pd.bdate_range("2024-01-01", periods=len(next(iter(paths.values()))))
    rows = [dict(date=d, ticker=t, open=p, high=p * 1.001, low=p * 0.999, close=p) for t, ps in paths.items() for d, p in zip(days, ps)]
    return pd.DataFrame(rows)


def test_replay_shares_and_calls():
    up = [100 * 1.01 ** k for k in range(12)]
    down = [100 * 0.99 ** k for k in range(12)]
    bars = T.Bars(_bars(dict(UP=up, DN=down)))
    idx = pd.MultiIndex.from_product([[bars.dates[0]], ["UP", "DN"]], names=["date", "ticker"])
    sel = pd.DataFrame(dict(vol=[0.01, 0.01]), index=idx)
    s = T.Strategy("x", "x", "x", 10, "shares", "rule", (1.0,), (1.0,))
    run = T.replay(bars, s, sel, [(1.0, 1.0), (T.NONE, T.NONE)])
    hit = run["res"][(1.0, 1.0)]
    unit = 0.01 * math.sqrt(10)
    assert list(hit["why"]) == [1, 2]
    assert 1.01 ** 3 * 1.001 < 1 + unit < 1.01 ** 4      # the level is jumped overnight, so the fill is the next open
    assert hit["net"] == pytest.approx([1.01 ** 4 - 1 - T.STOCK_COST, 0.99 ** 4 - 1 - T.STOCK_COST], abs=1e-6)
    held = run["res"][(T.NONE, T.NONE)]["net"]
    assert held == pytest.approx([1.01 ** 9 - 1 - T.STOCK_COST, 0.99 ** 9 - 1 - T.STOCK_COST], abs=1e-6)
    late = pd.DataFrame(dict(vol=[0.01]), index=pd.MultiIndex.from_tuples([(bars.dates[5], "UP")], names=["date", "ticker"]))
    assert len(T.replay(bars, s, late, [(1.0, 1.0)])["keep"]) == 0                   # the hold runs past the data: not counted

    o = T.Strategy("y", "y", "y", 5, "option", "rule", (0.5,), (0.5,), 1.0, 8, "weekly")
    r = T.replay(bars, o, sel, [(0.5, 0.5), (T.NONE, T.NONE)], side=np.array([1, -1]))["res"]
    assert list(r[(0.5, 0.5)]["why"]) == [1, 1]            # a call on the riser and a put on the faller both reach +50%
    assert (r[(0.5, 0.5)]["net"] >= 0.5 - T.OPTION_COST - 1e-9).all()      # jumped overnight: filled at the open, above the level
    wrong = T.replay(bars, o, sel, [(T.NONE, T.NONE)], side=np.array([-1, 1]))["res"][(T.NONE, T.NONE)]["net"]
    assert (wrong < -0.5).all() and (wrong >= -1).all()    # never more than the price paid


def test_gate_and_choice():
    days = pd.DatetimeIndex(np.repeat(pd.to_datetime([f"{y}-06-01" for y in range(2019, 2027)]), 200))
    good = np.tile(np.r_[np.full(120, 0.3), np.full(80, -0.2)], 8)
    t = T.tally(good, np.zeros(len(good), int), np.zeros(len(good), int), days)
    assert t["years"] == 8 and t["up_years"] == 8 and t["first_years"] == [2019, 2020, 2021, 2022] and t["win"] == pytest.approx(0.6)
    assert T.gate(t) == (True, None) and T.confidence(t, True) == "high"
    late_loss = good.copy()
    late_loss[days.year >= 2023] = -0.05
    ok, why = T.gate(T.tally(late_loss, np.zeros(len(good), int), np.zeros(len(good), int), days))
    assert not ok and "2023 to 2026" in why
    ok, why = T.gate(T.tally(-good, np.zeros(len(good), int), np.zeros(len(good), int), days))
    assert not ok and "above zero" in why
    assert T.gate(dict(n=10))[0] is False
    z = dict(why=np.zeros(len(good), np.int8), when=np.zeros(len(good), np.int16))
    rule, table = T.choose({(1.0, 0.5): dict(net=good, **z), (0.5, 0.5): dict(net=good - 0.1, **z), (1.0, T.NONE): dict(net=good + 1, **z)}, days, T.SWING)
    assert rule == (1.0, 0.5)                              # a rule without a stop is measured but never the ticket
    assert [r["chosen"] for r in table] == [True, False, False] and table[2]["stop"] is None


def test_ticket_numbers():
    day = pd.Timestamp("2026-12-14")
    k = T.ticket(T.POSITION, "YUM", 169.13, 0.011, day, (1.0, 0.7))
    assert k["action"] == "Buy call" and k["strike"] == 165 and k["expiry"] == "2027-03-19" and k["contract"] == "YUM Mar 19 '27 $165 call"
    assert k["sell_at"] == pytest.approx(2 * k["buy_at"]) and k["stop_at"] == pytest.approx(0.3 * k["buy_at"])
    assert k["risk"] == pytest.approx(70 * k["buy_at"]) and k["reward"] == pytest.approx(100 * k["buy_at"]) and k["max_loss"] == pytest.approx(100 * k["buy_at"])
    assert k["stock_stop"] < 169.13 < k["stock_target"] and k["source"] == "estimate" and k["exit_by"] > "2027-03-01"
    p = T.ticket(T.DAY, "YUM", 169.13, 0.011, day, (1.0, 0.5), side=-1)
    assert p["action"] == "Buy put" and p["exit_by"] == "2026-12-14" and p["stock_target"] < 169.13 < p["stock_stop"]
    s = T.ticket(T.SHARES, "YUM", 100.0, 0.01, day, (2.0, 2.5))
    u = 0.01 * math.sqrt(252)
    assert s["sell_at"] == pytest.approx(100 * (1 + 2 * u)) and s["stop_at"] == pytest.approx(100 * (1 - 2.5 * u)) and s["reward_to_risk"] == pytest.approx(0.8)
    assert T.ticket(T.SHARES, "YUM", None, 0.01, day, (2.0, 2.5)) is None


def test_routes(tmp_path, monkeypatch):
    (tmp_path / "plans").mkdir()
    (tmp_path / "all.json").write_text(json.dumps({"cols": ["ticker"], "rows": [["AAA"], ["ABC"]]}))
    (tmp_path / "trades.json").write_text(json.dumps({"strategies": []}))
    (tmp_path / "plans" / "index.json").write_text(json.dumps({"rows": []}))
    (tmp_path / "plans" / "A.json").write_text(json.dumps({"AAA": {"ticker": "AAA", "plans": []}}))
    for mod in (api, security):
        monkeypatch.setattr(mod, "ARTIFACT_DIR", tmp_path)
    monkeypatch.setattr(api, "_ART", tmp_path.resolve())
    monkeypatch.setattr(security, "_symbols", (0.0, frozenset()))
    monkeypatch.setattr(api, "_all", security.RateLimiter(1000))
    c = TestClient(api.app)
    assert c.get("/api/trades").json() == {"strategies": []}
    assert c.get("/api/plans").json() == {"rows": []}
    assert c.get("/api/plan/aaa").json()["ticker"] == "AAA"
    assert c.get("/api/plan/ABC").status_code == 404       # a known ticker with no plan on file
    assert c.get("/api/plan/ZZZ").status_code == 404       # not a ticker the pipeline knows
    assert c.get("/api/plan/%2e%2e").status_code in (400, 404)
