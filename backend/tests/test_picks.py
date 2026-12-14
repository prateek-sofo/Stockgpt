"""The confidence gate: a pick needs a bar that earlier calls cleared, and nothing may look ahead."""
import numpy as np
import pandas as pd

from stockgpt import picks, stockview
from stockgpt.config import PicksConfig
from stockgpt.sources import street

H = picks.Horizon("week", "1 week", 5, "r_fwd5", ("a", "b"), 1, True)


def _rows(n_days=700, n_tk=40, seed=0, signal=1.2):
    rng = np.random.default_rng(seed)
    idx = pd.MultiIndex.from_product([pd.bdate_range("2022-01-03", periods=n_days), [f"T{i:02d}" for i in range(n_tk)]], names=["date", "ticker"])
    a, b = rng.normal(size=len(idx)), rng.normal(size=len(idx))
    ret = 0.02 * (signal * a + rng.normal(size=len(idx)))
    ev = pd.DataFrame(dict(a=a, b=b, r_fwd5=ret, liquid=True, days_to_earn=30.0, sector=[f"S{i % 8}" for i in range(len(idx))]), index=idx)
    ev["up_week"] = (ret > 0).astype(float)
    ev["beat_week"] = (ret > ev.groupby(level="date")["r_fwd5"].transform("mean")).astype(float)
    ev["mkt_week"] = 0.0
    return ev


def test_confidence_separates_and_does_not_look_ahead():
    ev = _rows()
    up, beat, models = picks.walk_forward(ev, H, refit=63, start=300)
    ok = up.notna()
    assert ok.sum() > 0 and not up[ev.index.get_level_values("date") < ev.index.get_level_values("date").unique()[300]].notna().any()
    hi, lo = ev.loc[ok & (up > 0.7), "up_week"].mean(), ev.loc[ok & (up < 0.3), "up_week"].mean()
    assert hi > 0.75 and lo < 0.25
    # change every outcome from day 400 on: scores for days before the next refit after 400 + hold must not move
    dates = ev.index.get_level_values("date").unique()
    ev2 = ev.copy()
    late = ev2.index.get_level_values("date") >= dates[400]
    ev2.loc[late, "up_week"] = 1 - ev2.loc[late, "up_week"]
    up2, _, _ = picks.walk_forward(ev2, H, refit=63, start=300)
    early = ev.index.get_level_values("date") < dates[400]
    assert np.allclose(up[early & ok], up2[early & ok])


def test_bar_is_lowest_that_cleared_and_none_without_skill():
    cfg = PicksConfig(target_hit=0.60, min_history=50)
    ev = _rows()
    ev["p_up"], ev["p_beat"], _ = picks.walk_forward(ev, H, refit=63, start=300)
    hist = ev[ev["p_up"].notna()]
    bar, table = picks.choose_bar(hist, cfg, H)
    assert bar == cfg.bars[0] and table[0]["gained"] >= 0.60
    noise = _rows(signal=0.0, seed=3)
    noise["p_up"], noise["p_beat"], _ = picks.walk_forward(noise, H, refit=63, start=300)
    bar, _ = picks.choose_bar(noise[noise["p_up"].notna()], cfg, H)
    assert bar is None                                   # no skill, no picks


def test_select_caps_sector_skips_earnings_and_needs_the_bar():
    cfg = PicksConfig(max_picks=5, per_sector=2)
    idx = pd.MultiIndex.from_product([[pd.Timestamp("2026-01-05")], list("ABCDEFGH")], names=["date", "ticker"])
    d = pd.DataFrame(dict(p_up=[.9, .88, .86, .84, .82, .5, .8, .78], p_beat=.6, liquid=True, sector=["x", "x", "x", "y", "y", "z", "z", "w"],
                          days_to_earn=[30, 30, 30, 2, 30, 30, 30, 30.0]), index=idx)
    got = picks.select(d, 0.6, cfg, H).index.get_level_values("ticker").tolist()
    assert got == ["A", "B", "E", "G", "H"]              # C: third in sector x; D: earnings inside the hold; F: below the bar


def test_replay_uses_only_finished_calls():
    cfg = PicksConfig(target_hit=0.60, min_history=50)
    ev = _rows()
    ev["p_up"], ev["p_beat"], _ = picks.walk_forward(ev, H, refit=63, start=300)
    got, bar, _ = picks.replay(ev, H, cfg)
    assert len(got) and got["up_week"].mean() > 0.6
    assert got.groupby(level="date").size().max() <= cfg.max_picks


def test_verdict_words():
    m = dict(gained=0.64, beat=0.56, n=900)
    wk = lambda label, pick=False: dict(label=label, pick=pick, measured=m)
    assert stockview.verdict(None)["label"] == "No view"
    assert stockview.verdict(dict(liquid=True, week=wk("Likely to rise", True), quarter=wk("No clear edge")))["label"] == "Buy for the week"
    assert stockview.verdict(dict(liquid=True, week=wk("Likely to struggle"), quarter=wk("No clear edge")))["label"] == "Avoid for now"
    assert stockview.verdict(dict(liquid=True, week=wk("No clear edge"), quarter=wk("No clear edge")))["label"] == "No clear edge"
    assert stockview.verdict(dict(liquid=False, week=wk("Likely to rise", True), quarter=wk("No clear edge")))["label"] == "Leans up"


def test_street_reads():
    assert street._kind("Sale at price 129.72 per share.", 1) == "sell"
    assert street._kind("Purchase at price 10.00 per share.", 1) == "buy"
    assert street._kind("Stock Award(Grant) at price 0.00 per share.", 0) == "award"
    a = dict(count=20, buy=15, hold=4, sell=1, buy_share=0.75, buy_share_3m_ago=0.6, target_mean=120.0, price=100.0, upside=0.2,
             target_low=90.0, target_high=150.0, changes=[dict(action="down"), dict(action="up"), dict(action="main")])
    r = stockview.analysts_read(a)
    assert r["tone"] == "good" and "15 of 20" in r["lines"][0] and "20% above" in " ".join(r["lines"])
    i = dict(buys=0, sells=6, buyers=0, sellers=5, buy_value=0, sell_value=45e6)
    assert stockview.insiders_read(i)["tone"] == "watch"
    risks = stockview.street_risks(dict(facts=dict(short_pct_float=0.2, pe=80, profit_margin=0.1, debt_to_equity=300), analysts=a, insiders=i))
    assert len(risks) == 4
