"""The long-history ranking model: it must not see the future, and the app must use exactly its scores."""
import numpy as np
import pandas as pd
import pytest

from stockgpt import horizon
from stockgpt.backtest import SwingBook
from stockgpt.config import SETTINGS


@pytest.fixture(scope="module")
def data():
    rng = np.random.default_rng(3)
    dates = pd.bdate_range("2019-01-01", periods=520)
    tk = [f"T{i:03d}" for i in range(130)]
    r = rng.normal(0, 0.015, (len(dates), len(tk))) + rng.normal(0, 0.008, (len(dates), 1))
    gap = rng.normal(0, 0.006, r.shape)
    c = 50 * np.exp(np.cumsum(r, axis=0))
    prev = np.vstack([np.full((1, len(tk)), 50.0), c[:-1]])
    o = prev * np.exp(gap)
    f = lambda a: a.reshape(-1)
    px = pd.DataFrame(dict(date=np.repeat(dates.values, len(tk)), ticker=np.tile(tk, len(dates)), open=f(o), high=f(np.maximum(o, c) * 1.004),
                           low=f(np.minimum(o, c) * .996), close=f(c), volume=f(rng.uniform(1e6, 5e6, r.shape))))
    ev = pd.DataFrame(dict(ticker=np.repeat(tk, 8), form="8-K", items="2.02,9.01", session="post",
                           date=np.concatenate([dates[np.sort(rng.choice(np.arange(30, 519), 8, replace=False))].values for _ in tk])))
    fu = pd.DataFrame(dict(ticker=np.repeat(tk, 6), report_date=np.tile(dates[[40, 100, 160, 220, 290, 400]].values, len(tk))))
    for k in ("gross_margin", "operating_margin", "net_margin", "fcf_margin", "revenue_growth_yoy", "eps_growth_yoy"):
        fu[k] = rng.normal(0.1, 0.1, len(fu))
    fu["shares"] = rng.uniform(1e8, 1.1e8, len(fu))
    sec = pd.DataFrame(dict(ticker=tk, sic=[3571 + 100 * (i % 9) for i in range(len(tk))], sector=[f"S{i % 5}" for i in range(len(tk))]))
    return dict(px=px, events=ev, fundamentals=fu, sectors=sec), dates


def test_signals_do_not_use_the_day_itself_or_later(data):
    d, dates = data
    day = dates[-30]
    cut = {**d, "px": d["px"][d["px"]["date"] <= day].copy()}
    blank = cut["px"]["date"] == day                          # before the open nothing is known about the day itself
    cut["px"].loc[blank, ["open", "high", "low", "close", "volume"]] = np.nan
    cut["events"] = d["events"][d["events"]["date"] < day]
    cut["fundamentals"] = d["fundamentals"][d["fundamentals"]["report_date"] < day]
    full, early = horizon.Market(d), horizon.Market(cut)
    assert (full.liq.loc[day] == early.liq.loc[day]).all() and full.liq.loc[day].sum() > 100
    a, b = dict(horizon.signals(full, d)), dict(horizon.signals(early, cut))
    assert set(a) == set(horizon.FEATURES)
    for k in horizon.FEATURES:
        np.testing.assert_allclose(a[k].loc[day].values, b[k].loc[day].values, rtol=1e-6, atol=1e-9, err_msg=k)


def test_target_carries_no_bet_on_the_market_or_calm_stocks(data):
    d, _ = data
    t = horizon.Table(d)
    y = t.target(5)
    last = np.isfinite(y).any(axis=1).nonzero()[0].max()
    assert last == len(t.m.dates) - 5                          # the final days have no five-day outcome yet
    i = last
    ok = np.isfinite(y[i])
    w = y[i, ok] * np.sqrt(5)                                  # weighted residual: no relation left with beta
    b = t.m.beta.values[i, ok] / t.m.sig.values[i, ok]
    assert abs(np.dot(w, b)) < 1e-2 * np.linalg.norm(w) * np.linalg.norm(b)


def test_training_stops_before_labels_reach_the_test_period(data, monkeypatch):
    d, _ = data
    t = horizon.Table(d)
    y = np.full(t.liq.shape, np.nan, np.float32)
    seen = {}

    class Fake:
        def __init__(self, **k): pass
        def fit(self, X, Y): seen.update(n=len(Y), lo=Y.min(), hi=Y.max()); return self
    monkeypatch.setattr(horizon, "Ridge", Fake)
    monkeypatch.setattr(horizon.lgb, "LGBMRegressor", Fake)
    end = 400
    y[:] = np.random.default_rng(0).standard_cauchy(y.shape)   # wild outliers
    horizon.fit(t, y, 21, end)
    days = np.arange(0, end - 21 - 5, 5)
    assert seen["n"] == int(t.liq[days].sum())
    assert -0.5 <= seen["lo"] and seen["hi"] <= 0.5            # learns places within the day, not raw returns


def test_history_is_rescaled_to_current_prices():
    days = pd.bdate_range("2018-12-28", periods=6)
    one = lambda d, p, v: pd.DataFrame(dict(date=d, ticker="A", open=p, high=p, low=p, close=p, volume=v))
    base = one(days[:4], 100.0, 10.0)
    now = one(days[2:], 50.0, 20.0)                            # a 2-for-1 split since the history was saved
    s = horizon.splice(base, now).sort_values("date")
    assert list(s["close"]) == [50.0] * 6 and list(s["volume"]) == [20.0] * 6 and not s.duplicated(["date", "ticker"]).any()


def test_app_reads_the_stored_scores(tmp_path, monkeypatch):
    monkeypatch.setattr(horizon, "DIR", tmp_path)
    horizon.scores.cache_clear()
    ix = pd.MultiIndex.from_tuples([(pd.Timestamp("2024-01-02"), "A"), (pd.Timestamp("2024-01-02"), "B"), (pd.Timestamp("2019-06-03"), "A")], names=["date", "ticker"])
    assert horizon.lookup(ix) is None                          # nothing stored: the older model is used
    pd.DataFrame(dict(day=[2.0], swing=[-1.0]), index=ix[:1]).to_parquet(tmp_path / "oos.parquet")
    horizon.scores.cache_clear()
    g = horizon.lookup(ix)
    assert g["mu"].iloc[0] == pytest.approx(2 * horizon.DAY_SCALE) and g["mu5"].iloc[0] == pytest.approx(-horizon.SWING_SCALE)
    assert g["mu"].iloc[1] == 0 and np.isnan(g["mu"].iloc[2])  # new listing: no view; unscored day: left to the older model
    horizon.scores.cache_clear()


def test_swing_book_holds_until_the_rank_has_clearly_moved(monkeypatch):
    monkeypatch.setattr(SETTINGS.risk, "swing_k", 5)
    days, tk = pd.bdate_range("2024-01-01", periods=3), [f"S{i:02d}" for i in range(40)]
    rows = []
    for n, d in enumerate(days):
        for i, t in enumerate(tk):
            s = float(-i)
            if n == 1 and t == "S00": s = -7.5                 # slips to 8th of 40: kept
            if n == 2 and t == "S00": s = -20.5                # middle of the pack: sold
            rows.append(dict(date=d, ticker=t, mu5=s, liquid=True, open_px=100.0 + n * (i == 0), close_px=100.0))
    sig = pd.DataFrame(rows).set_index(["date", "ticker"])
    b = SwingBook(sig)
    cost = SETTINGS.costs.stock_slippage_bps / 1e4
    r0, c0 = b.step(days[0], sig.xs(days[0], level="date", drop_level=False))
    assert not c0 and r0 == pytest.approx(0.01 / 5 - 2 * cost)  # S00 is up 1% open to open; ten names bought or shorted
    _, c1 = b.step(days[1], sig.xs(days[1], level="date", drop_level=False))
    assert not c1 and "S00" in b.side[1]
    _, c2 = b.step(days[2], sig.xs(days[2], level="date", drop_level=False))
    assert [x["ticker"] for x in c2] == ["S00"] and c2[0]["ret"] == pytest.approx(0.02 - 2 * cost, abs=1e-5)


def test_stored_backtest_takes_the_new_scores(tmp_path, monkeypatch):
    from stockgpt.pipeline import rescore
    monkeypatch.setattr(horizon, "DIR", tmp_path)
    ix = pd.MultiIndex.from_product([pd.to_datetime(["2023-01-03", "2024-01-03"]), [f"S{i}" for i in range(2500)]], names=["date", "ticker"])
    rng = np.random.default_rng(1)
    day = rng.normal(size=len(ix))
    pd.DataFrame(dict(day=day, swing=-day), index=ix).to_parquet(tmp_path / "oos.parquet")
    horizon.scores.cache_clear()
    old = pd.DataFrame(dict(mu=0.5, mu5=0.5, p_up=0.5, p_cal=0.5, exp_absz=1.0), index=ix)
    out, slope = rescore(old, pd.Series(0.5 * day * horizon.DAY_SCALE, index=ix))
    assert np.allclose(out["mu"], day * horizon.DAY_SCALE) and np.allclose(out["mu5"], -day * horizon.SWING_SCALE)
    assert slope == pytest.approx(0.5)                         # 2024 is scaled by what 2023 showed
    assert rescore(out, pd.Series(0.0, index=ix))[1] is None   # already done: left alone
    horizon.scores.cache_clear()
