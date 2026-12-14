"""The gate on picks: measured rates only, a floor in every year, and nothing may look ahead."""
import numpy as np
import pandas as pd

from stockgpt import picks, stockview
from stockgpt.config import PicksConfig
from stockgpt.sources import street

H = picks.WEEK


def _rows(n_days=1300, n_tk=40, seed=0, edge=0.8, bad_year=None):
    """Synthetic history. Group 1 (the steadiest) gains more often by `edge`; `bad_year` turns that off for one year."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2020-01-01", periods=n_days)
    idx = pd.MultiIndex.from_product([days, [f"T{i:02d}" for i in range(n_tk)]], names=["date", "ticker"])
    tk = np.tile(np.arange(n_tk), n_days)
    grp = 1 + tk % 5
    yr = idx.get_level_values("date").year.values
    drift = np.where(grp == 1, edge, 0.0)
    if bad_year:
        drift = np.where(yr == bad_year, -0.5, drift)
    ret = 0.02 * (drift + rng.normal(size=len(idx)))
    ev = pd.DataFrame(dict(r_fwd5=ret, liquid=True, grp=grp.astype(float), vol=0.005 * grp, lt=rng.uniform(size=len(idx)), margin=0.1,
                           sector=[f"S{i % 8}" for i in tk]), index=idx)
    ev["up_week"] = (ret > 0).astype(float)
    ev["mkt_week"] = ev.groupby(level="date")["r_fwd5"].transform("mean")
    ev["beat_week"] = (ret > ev["mkt_week"]).astype(float)
    return ev


def test_group_rates_are_measured_and_the_gate_needs_every_year():
    cfg = PicksConfig(target_hit=0.60, floor_year=0.50, min_years=4)
    ev = _rows()
    gs = picks.group_stats(ev, H)
    assert gs[1]["gained"] > 0.7 and abs(gs[3]["gained"] - 0.5) < 0.03 and len(gs[1]["years"]) >= 4
    assert picks.gate(gs[1], cfg)[0] and not picks.gate(gs[3], cfg)[0]
    bad = picks.group_stats(_rows(bad_year=2022), H)[1]          # still above 60% overall, but one year below the floor
    ok, why = picks.gate(bad, cfg)
    assert bad["gained"] > 0.6 and bad["worst_year"] == 2022 and not ok and "2022" in why
    few = picks.group_stats(_rows(n_days=500), H)[1]             # two years of history is not enough
    assert not picks.gate(few, cfg)[0]


def test_select_is_steady_profitable_capped_and_uses_nothing_from_the_future():
    cfg = PicksConfig(max_picks=5, per_sector=2)
    idx = pd.MultiIndex.from_product([[pd.Timestamp("2026-01-05")], list("ABCDEFGHI")], names=["date", "ticker"])
    d = pd.DataFrame(dict(lt=[.9, .88, .86, .84, .82, .99, .8, .78, .7], grp=[1, 1, 1, 1, 1, 2, 1, 1, 1.0], vol=[.01] * 8 + [.001], liquid=True,
                          margin=[.1, .1, .1, -.2, .1, .1, .1, .1, .1], sector=["x", "x", "x", "y", "y", "z", "z", "w", "w"]), index=idx)
    got = picks.select(d, cfg).index.get_level_values("ticker").tolist()
    assert got == ["A", "B", "E", "G", "H"]      # C: third in sector x; D: loses money; F: not in the steadiest group; I: price pinned
    ev = _rows(n_days=300)
    a = picks.select(ev, cfg)
    ev2 = ev.copy()
    ev2["r_fwd5"] = -ev2["r_fwd5"]                                # outcomes play no part in what is picked
    assert a.index.equals(picks.select(ev2, cfg).index)
    assert a.groupby(level="date").size().max() <= cfg.max_picks


def test_record_and_labels():
    cfg = PicksConfig()
    ev = _rows()
    rec = picks.record(picks.select(ev, cfg), H)
    assert rec["picks"] > 1000 and rec["gained"] > 0.7 and len(rec["by_year"]) >= 4
    t = dict(gained=0.66, n=5000)
    assert picks._label(t, True, True, 0.6) == "Likely to rise"
    assert picks._label(t, False, True, 0.6) == "Leans up"
    assert picks._label(dict(gained=0.52, n=5000), False, False, 0.52) == "No clear edge"
    assert picks._label(dict(gained=0.50, n=5000), False, False, 0.56) == "Below-average odds"
    assert picks._label(dict(gained=0.44, n=5000), False, False, 0.52) == "Leans down"
    assert picks._label(dict(gained=0.9, n=20), False, False, 0.5) == "No view"


def test_verdict_words():
    m = dict(gained=0.68, beat=0.5, n=9000, worst_year=2022, worst_gained=0.55)
    v = lambda label, pick=False: dict(label=label, pick=pick, measured=m, horizon="1 year")
    none = v("No clear edge")
    assert stockview.verdict(None)["label"] == "No view"
    assert stockview.verdict(dict(liquid=True, week=none, quarter=none, year=v("Likely to rise", True)))["label"] == "Buy to hold"
    assert stockview.verdict(dict(liquid=True, week=none, quarter=none, year=v("Leans up")))["label"] == "Leans up"
    assert stockview.verdict(dict(liquid=True, week=none, quarter=v("Below-average odds"), year=none))["label"] == "Higher risk"
    assert stockview.verdict(dict(liquid=True, week=none, quarter=none, year=none))["label"] == "No clear edge"
    assert stockview.verdict(dict(liquid=False, week=none, quarter=none, year=v("Leans up")))["label"] == "Leans up"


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
