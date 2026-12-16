"""The heavily traded index funds: Nasdaq 100 and S&P 500, at one, two and three times the index's daily move, both ways.

A rise is traded by buying QQQ, QLD (2x), TQQQ (3x) or SPY, SSO (2x), UPRO (3x). A fall is traded by buying a fund that gains
when the index drops: PSQ, QID (2x), SQQQ (3x) or SH, SDS (2x), SPXU (3x). Buying one of those can lose no more than was paid.

Two mirrored rules, both read from the index fund's closes up to the day before:
  up      the index fell 3% or more over the past 5 sessions
  down    the index rose 3% or more over the past 5 sessions while still below its 200-day average
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import DATA_DIR

FAMILIES = {"QQQ": dict(name="Nasdaq 100", up=("QQQ", "QLD", "TQQQ"), down=("PSQ", "QID", "SQQQ")),
            "SPY": dict(name="S&P 500", up=("SPY", "SSO", "UPRO"), down=("SH", "SDS", "SPXU"))}
NAMES = {"QQQ": "Nasdaq 100 fund", "QLD": "Nasdaq 100, 2 times up", "TQQQ": "Nasdaq 100, 3 times up",
         "PSQ": "Nasdaq 100, gains when it falls", "QID": "Nasdaq 100, 2 times down", "SQQQ": "Nasdaq 100, 3 times down",
         "SPY": "S&P 500 fund", "SSO": "S&P 500, 2 times up", "UPRO": "S&P 500, 3 times up",
         "SH": "S&P 500, gains when it falls", "SDS": "S&P 500, 2 times down", "SPXU": "S&P 500, 3 times down"}
MOVE = 0.03


def load(start: str = "1999-01-01") -> pd.DataFrame:
    """Daily bars, downloaded again each run because dividends and splits change past prices. The last good copy is kept."""
    path = DATA_DIR / "tradefunds.parquet"
    try:
        import yfinance as yf
        raw = yf.download(list(NAMES), start=start, auto_adjust=True, progress=False, threads=False)
        df = raw.stack(level=1, future_stack=True).reset_index()
        df.columns = [str(c).lower() for c in df.columns]
        df = df.dropna(subset=["open", "close"])[["date", "ticker", "open", "high", "low", "close", "volume"]]
        df["date"] = pd.to_datetime(df["date"]).dt.tz_localize(None)
        if df["ticker"].nunique() == len(NAMES):
            df.to_parquet(path, index=False)
            return df
    except Exception:
        pass
    return pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=["date", "ticker", "open", "high", "low", "close", "volume"])


def signals(px: pd.DataFrame, scan: pd.Timestamp) -> pd.DataFrame:
    """One row per fund and session, the scan day included: what was known before that session's open."""
    px = px[px["date"] < scan]                                # a half-finished bar for the scan day is not used
    c = px.pivot(index="date", columns="ticker", values="close").sort_index()
    c = c.reindex(c.index.union([scan]))
    prev = c.shift(1)
    vol = np.log(c / c.shift(1)).rolling(20, min_periods=15).std().shift(1)
    out = []
    for base, f in FAMILIES.items():
        wk, trend = prev[base] / prev[base].shift(5) - 1, prev[base] / prev[base].rolling(200, min_periods=200).mean() - 1
        for d, names in (("up", f["up"]), ("down", f["down"])):
            on = (wk <= -MOVE) if d == "up" else (wk >= MOVE) & (trend < 0)
            for t in names:
                if t in c:
                    out.append(pd.DataFrame(dict(date=c.index, ticker=t, way=d, base=base, on=on.values, index_ret5=wk.values, index_trend=trend.values,
                                                 prev_close=prev[t].values, vol=vol[t].values)))
    x = pd.concat(out).dropna(subset=["prev_close", "vol", "index_ret5"])
    return x.set_index(["date", "ticker"]).sort_index()
