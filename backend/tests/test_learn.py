import json

import numpy as np
import pandas as pd

from stockgpt import learn


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(learn, "DIR", tmp_path / "learn")
    monkeypatch.setattr(learn, "SNAP", tmp_path / "learn" / "snapshots")
    monkeypatch.setattr(learn, "BRIEFS", tmp_path / "learn" / "briefs")
    monkeypatch.setattr(learn, "DATA_DIR", tmp_path)
    monkeypatch.setattr(learn, "_policy_cache", None)
    monkeypatch.setattr(learn, "_sectors", None)
    tks = [f"T{i}" for i in range(40)]
    pd.DataFrame(dict(ticker=tks, sector=["Tech"] * 20 + ["Energy"] * 20)).to_parquet(tmp_path / "tickers.parquet")
    dates = pd.bdate_range("2026-08-03", "2026-12-01")
    rng = np.random.default_rng(0)
    rows = []
    for d in dates:
        for i, t in enumerate(tks):
            o = 100 + rng.normal()
            c = o * (1 + (0.03 if (d == dates[-1] and i < 20) else rng.normal(0, 0.01)))   # Tech rallies on the last day
            rows.append(dict(date=d, ticker=t, open=o, close=c))
    pd.DataFrame(rows).to_parquet(tmp_path / "prices.parquet")
    pd.DataFrame(dict(published_at=pd.to_datetime(["2026-12-01 15:00"], utc=True), ticker=["T25"], headline=["T25 wins contract"])).to_parquet(tmp_path / "news.parquet")
    return tks


def test_daily_grades_and_explains(tmp_path, monkeypatch):
    tks = _setup(tmp_path, monkeypatch)
    brief = dict(scan_date="2026-12-01", made_at="2026-12-01T12:00:00+00:00", universe=tks,
                 longs=[dict(ticker="T30", action="BUY")], shorts=[dict(ticker="T5", action="SHORT"), dict(ticker="T25", action="SHORT")])
    learn.keep_brief(brief)
    later = {**brief, "made_at": "2026-12-01T17:00:00+00:00", "longs": [dict(ticker="T1", action="BUY")]}
    learn.keep_brief(later)                                         # after the open: must not replace the record
    assert json.loads((learn.BRIEFS / "2026-12-01.json").read_text())["longs"][0]["ticker"] == "T30"
    assert learn.daily() == ["2026-12-01"]
    rep = json.loads((learn.DIR / "report.json").read_text())
    by = {p["ticker"]: p for p in rep["picks"]}
    assert by["T5"]["correct"] is False and by["T5"]["cause"] == "its sector moved"        # shorted into the Tech rally
    assert by["T25"]["cause"] in ("news during the session",) or by["T25"]["correct"]
    assert rep["days"][0]["fair"] is True and rep["totals"]["picks"] == 3


def test_adjust_sector_neutral_and_skip(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    idx = pd.MultiIndex.from_product([[pd.Timestamp("2026-12-01")], ["T0", "T1", "T30", "T31"]], names=["date", "ticker"])
    df = pd.DataFrame(dict(is_earnings=[0, 1, 0, 0], news_on_count=[0, 0, 0, 0]), index=idx)
    mu = np.array([1.0, 3.0, -1.0, 0.0])
    assert np.allclose(learn.adjust(df, mu, dict(skip_events=True)), [1, 0, -1, 0])
    assert np.allclose(learn.adjust(df, mu, dict(sector_neutral=True)), [-1, 1, -0.5, 0.5])
    assert np.allclose(learn.adjust(df, mu, dict()), mu)
