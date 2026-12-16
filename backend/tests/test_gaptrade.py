"""The paper test of the opening-gap trade: nothing after the entry time may decide a trade, inputs lock at the
open, and replayed days never enter the result."""
import json
import re

import numpy as np
import pandas as pd
import pytest

from stockgpt import gaptrade as g
from stockgpt.config import ROOT

DAY, BEFORE = pd.Timestamp("2026-12-17"), pd.Timestamp("2026-12-16")
NAMES = [f"S{i:03d}" for i in range(400)]


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "DATA_DIR", tmp_path)
    monkeypatch.setattr(g, "ARTIFACT_DIR", tmp_path)
    monkeypatch.setattr(g, "DIR", tmp_path / "gaptrade")
    rng = np.random.default_rng(0)
    days = pd.bdate_range(end=BEFORE, periods=200)
    c = 50 * np.exp(np.cumsum(rng.normal(0, .02, (200, 400)), axis=0))
    pd.DataFrame(dict(date=np.repeat(days, 400), ticker=NAMES * 200, close=c.ravel())).to_parquet(tmp_path / "prices.parquet")
    (tmp_path / "horizon").mkdir()
    ix = pd.MultiIndex.from_product([[DAY], NAMES], names=["date", "ticker"])
    pd.DataFrame(dict(day=rng.normal(size=400), ranked=True), index=ix).to_parquet(tmp_path / "horizon" / "live.parquet")
    return tmp_path


def make_bars(seed=1, names=NAMES):
    rng, rows = np.random.default_rng(seed), []
    for t in names:
        p, o = 50.0, 50.0 * (1 + rng.normal(0, .02))
        e, x = o * (1 + rng.normal(0, .005)), o * (1 + rng.normal(0, .02))
        rows += [(BEFORE, "15:55", t, p, p), (DAY, "09:30", t, o, e), (DAY, "09:35", t, e, e), (DAY, "15:55", t, x, x)]
    return pd.DataFrame(rows, columns=["day", "hm", "ticker", "open", "close"])


def at(hm, day=DAY):
    return pd.Timestamp(f"{day.date()} {hm}", tz=g.ET)


def test_inputs_lock_at_the_open(place):
    assert g.freeze(at("08:45")) == "2026-12-17"
    first = (g.DIR / "2026-12-17.inputs.json").read_text()
    assert g.freeze(at("09:30")) is None
    assert (g.DIR / "2026-12-17.inputs.json").read_text() == first


def test_a_day_is_graded_after_the_close_and_once(place):
    g.freeze(at("08:45"))
    get = lambda names, period: make_bars()
    assert g.settle(get, at("15:59")) == []
    assert g.settle(get, at("17:30")) == ["2026-12-17"]
    assert g.settle(get, at("17:40")) == []
    d = json.loads((g.DIR / "2026-12-17.json").read_text())
    a = d["arms"]["gap"]
    assert a["n"] == 20 and sum(t["action"] == "BUY" for t in a["trades"]) == 10
    assert a["net"] == pytest.approx(a["gross"] - g.RULES["cost"])
    t = a["trades"][0]
    assert t["gross"] == pytest.approx(t["exit"] / t["entry"] - 1, abs=1e-4)


def test_prices_after_the_open_never_change_the_choice():
    x = pd.DataFrame(dict(score=np.linspace(-1, 1, 400), sig=.02, beta=1.0), index=NAMES)
    b = make_bars()
    late = b.copy()
    late.loc[late["hm"] >= "09:35", ["open", "close"]] *= np.random.default_rng(5).uniform(.9, 1.1, ((late["hm"] >= "09:35").sum(), 1))
    late.loc[late["day"] == BEFORE, ["open", "close"]] = 50.0
    pick = lambda q: [(t["ticker"], t["action"]) for t in g.trades(x, g.day_table(q, DAY))["arms"]["gap"]["trades"]]
    assert pick(b) == pick(late)


def test_it_buys_what_fell_and_shorts_what_jumped():
    x = pd.DataFrame(dict(score=0.0, sig=.02, beta=1.0), index=NAMES)
    r = g.trades(x, g.day_table(make_bars(), DAY))["arms"]["gap"]["trades"]
    assert all(t["gap"] < 0 for t in r if t["action"] == "BUY") and all(t["gap"] > 0 for t in r if t["action"] == "SHORT")


def test_a_day_with_missing_prices_waits(place):
    g.freeze(at("08:45"))
    assert g.settle(lambda n, p: make_bars(names=NAMES[:200]), at("17:30")) == []
    assert g.settle(lambda n, p: pd.DataFrame(columns=["day", "hm", "ticker", "open", "close"]), at("17:30")) == []
    assert g.settle(lambda n, p: make_bars(), at("17:30")) == ["2026-12-17"]


def test_replayed_days_stay_out_of_the_result(place):
    live = pd.read_parquet(place / "horizon" / "live.parquet")
    live.to_parquet(place / "horizon" / "oos.parquet")
    assert g.replay(lambda n, p: make_bars()) == 1
    i = g.index()
    assert i["arms"]["gap"]["days"] == 0 and i["replay"]["arms"]["gap"]["days"] == 1 and i["state"] == "early"


def test_traits_use_earlier_closes_only(place):
    px = pd.read_parquet(place / "prices.parquet")
    liquid = pd.DataFrame(True, index=[BEFORE], columns=NAMES)
    a = g.traits(px, liquid)
    px.loc[px["date"] == BEFORE, "close"] *= 1.3
    b = g.traits(px, liquid)
    for p, q in zip(a, b):
        pd.testing.assert_frame_equal(p, q)


@pytest.mark.parametrize("days,net,t,want", [(59, .01, 9, "early"), (60, .001, 1.0, "open"), (60, -.002, -2.5, "failed"),
                                              (330, .001, 2.1, "passed"), (330, .001, 1.5, "failed")])
def test_the_verdict_follows_the_rule_set_in_advance(days, net, t, want):
    assert g.verdict(dict(days=days, net=net, t=t))[0] == want


def test_the_server_job_freezes_and_grades():
    job = (ROOT / "infra" / "aws" / "daily.sh").read_text()
    assert re.search(r"stockgpt\.horizon.*stockgpt\.gaptrade settle.*stockgpt\.gaptrade freeze", job, re.S)
