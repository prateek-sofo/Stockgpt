"""The opening-gap day trade, on paper only.

Research in December 2026 found that the one-day score earns less than it costs to trade, and that what it
earns is gone minutes after the open. Adding a bet against the opening gap did better before costs in 2012-19,
2020-23 and 2024-26, but that test bought at the exact opening price, which nobody can do after seeing the gap.
This module finds out what is left for someone who buys five minutes later, on days that had not happened yet.

  freeze   before the open: store each stock's one-day score, normal daily move and market sensitivity.
           From the open on the file cannot change.
  settle   after the close: read that day's 5-minute prices, apply RULES, record every trade.
  replay   the same rules on the last 59 days or so. Those days were looked at while the rule was being
           chosen, so they are kept apart and never counted in the result.

RULES are fixed. Changing one starts a new test: raise VERSION, and the old days stay under the old one.
The trades are worked out from recorded prices after the close rather than from live quotes, because 600 quotes
cannot be read in the five minutes between the open and the entry. Nothing later than 9:35 decides a trade.

    python -m stockgpt.gaptrade freeze | settle | replay
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .config import ARTIFACT_DIR, DATA_DIR

VERSION = "gap-1"
RULES = dict(side=10,             # stocks bought, and stocks shorted
             entry="09:35",       # New York time
             max_gap=0.6,         # a bigger move than this is a split or a bad price
             cost=0.001,          # round trip, per trade
             position=1000.0)     # dollars in each stock
ARMS = {"gap": "Score and gap", "score": "Score alone"}        # the test, and the same entry without the gap
EARLY, ENOUGH = 60, 330           # sessions: a first look, and enough to tell a 0.10% edge from luck
DIR = ARTIFACT_DIR / "gaptrade"
ET = "America/New_York"


def _now() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(timezone.utc))


def _at(day, hm: str) -> pd.Timestamp:
    return pd.Timestamp(f"{pd.Timestamp(day).date()} {hm}", tz=ET)


def _write(path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":"), default=str))
    tmp.replace(path)


# ------------------------------------------------------------------------------------------ before the open
def traits(px: pd.DataFrame, liquid: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Each stock's normal daily move and market sensitivity on every day of `liquid` (day by stock, True where
    the stock was ranked), from earlier closes only. As in horizon.Market, with the ranked stocks themselves as the market."""
    c = px.pivot_table(index="date", columns="ticker", values="close", observed=True).sort_index()
    c = c.where(c > 0).reindex(index=c.index.union(liquid.index), columns=liquid.columns)
    lr = np.log(c / c.shift(1)).clip(-1, 1)
    sig = lr.ewm(span=20, min_periods=15).std().shift(1).clip(lower=0.004)
    mk = lr.mean(axis=1)
    b = lr.rolling(120, min_periods=50).cov(mk).div(mk.rolling(120, min_periods=50).var(), axis=0).shift(1)
    return sig.reindex(liquid.index), (b.clip(-0.5, 3.5) * 0.7 + 0.3).reindex(liquid.index)


def _prices(tickers) -> pd.DataFrame:
    p = pd.read_parquet(DATA_DIR / "prices.parquet", columns=["date", "ticker", "close"])
    p["date"], p["ticker"] = pd.to_datetime(p["date"]), p["ticker"].astype(str)
    return p[p["ticker"].isin(set(tickers)) & (p["date"] >= p["date"].max() - pd.Timedelta(days=420))]


def _inputs(scores: pd.DataFrame) -> dict[pd.Timestamp, pd.DataFrame]:
    """Per day: score, sig and beta of every ranked stock."""
    s = scores[scores["ranked"]]["day"].unstack()
    s.columns = s.columns.astype(str)
    sig, beta = traits(_prices(s.columns), s.notna())
    return {d: pd.DataFrame({"score": s.loc[d], "sig": sig.loc[d], "beta": beta.loc[d]}).dropna() for d in s.index}


def freeze(now: pd.Timestamp | None = None) -> str | None:
    """Store the inputs for the next session. A later scan replaces them until the open, never after."""
    now = now or _now()
    live = pd.read_parquet(ARTIFACT_DIR / "horizon" / "live.parquet", columns=["day", "ranked"])
    (day, x), = _inputs(live).items()
    name = str(day.date())
    if now >= _at(day, "09:30"):
        print(f"gap trade: {name} has already opened; nothing stored")
        return None
    if len(x) < 300:
        raise RuntimeError(f"only {len(x)} stocks have a score for {name}")
    _write(DIR / f"{name}.inputs.json", dict(
        date=name, version=VERSION, frozen_at=now.isoformat(),
        stocks={t: [round(float(v), 6) for v in r] for t, r in zip(x.index, x[["score", "sig", "beta"]].values)}))
    return name


# ----------------------------------------------------------------------------------------- after the close
def bars(tickers, period: str) -> pd.DataFrame:
    """Five-minute prices in regular hours: day, hm, ticker, open, close."""
    import yfinance as yf
    sym = {t.replace(".", "-"): t for t in tickers}
    out, names = [], list(sym)
    for i in range(0, len(names), 100):
        raw = yf.download(names[i:i + 100], period=period, interval="5m", prepost=False, progress=False, threads=False,
                          auto_adjust=False, group_by="column")
        if raw is None or raw.empty:
            continue
        idx = raw.index.tz_convert(ET)
        q = pd.DataFrame({k: raw[k.title()].set_axis(idx).rename_axis(index="t", columns="ticker").stack() for k in ("open", "close")})
        out.append(q.dropna().reset_index())
        time.sleep(1.0)
    if not out:
        return pd.DataFrame(columns=["day", "hm", "ticker", "open", "close"])
    b = pd.concat(out, ignore_index=True)
    b["day"], b["hm"] = b["t"].dt.tz_localize(None).dt.normalize(), b["t"].dt.strftime("%H:%M")
    b["ticker"] = b["ticker"].map(sym)
    return b[(b["hm"] >= "09:30") & (b["hm"] < "16:00")].drop(columns="t")


def day_table(b: pd.DataFrame, day) -> pd.DataFrame | None:
    """Per stock: the close before, the open, the price at the entry time and the close. None if `day` or the
    session before it is missing."""
    from .sessions import SESSION
    day = pd.Timestamp(day)
    d, p = b[b["day"] == day], b[b["day"] == (day - SESSION).normalize()]
    if not len(d) or not len(p):
        return None
    last = lambda x: x.sort_values("hm").groupby("ticker").tail(1).set_index("ticker")
    at = lambda hm: d[d["hm"] == hm].set_index("ticker")["open"]
    end = last(d)
    end = end[end["hm"] >= d["hm"].max()[:3] + "30"]            # trading in the last half hour, so the close is a close
    return pd.DataFrame({"prev": last(p)["close"], "open": at("09:30"), "entry": at(RULES["entry"]), "exit": end["close"]})


def trades(x: pd.DataFrame, t: pd.DataFrame) -> dict:
    """Apply RULES to one day. `x`: score, sig, beta, known before the open. `t`: from day_table."""
    z = x.join(t[["prev", "open"]], how="inner").dropna()
    z["gap"] = z["open"] / z["prev"] - 1
    z = z[z["gap"].abs() < RULES["max_gap"]]
    z["gz"] = (z["gap"] - z["beta"] * z["gap"].mean()) / z["sig"]
    z["both"] = z["score"].rank(pct=True) - z["gz"].rank(pct=True)
    px = t.reindex(z.index)                                     # chosen first; only then is the rest of the day read
    move = px["exit"] / px["entry"] - 1
    market, k, arms = float(move.mean()), RULES["side"], {}
    for arm, col in (("gap", "both"), ("score", "score")):
        o = z[col].sort_values(kind="mergesort").index
        rows = []
        for tk, sgn in [(a, 1) for a in o[::-1][:k]] + [(a, -1) for a in o[:k]]:
            m = move.get(tk)
            if not np.isfinite(m):                              # halted or no price at the entry time: no trade
                continue
            rows.append(dict(ticker=tk, action="BUY" if sgn > 0 else "SHORT", gap=round(float(z.at[tk, "gap"]), 5),
                             entry=round(float(px.at[tk, "entry"]), 4), exit=round(float(px.at[tk, "exit"]), 4),
                             gross=round(sgn * float(m), 6), net=round(sgn * float(m) - RULES["cost"], 6), right=bool(sgn * (m - market) > 0),
                             from_open=round(sgn * float(px.at[tk, "exit"] / px.at[tk, "open"] - 1), 6)))
        g = pd.DataFrame(rows)
        side = lambda a, c: float(g[g["action"] == a][c].mean()) if (g["action"] == a).any() else 0.0
        both = lambda c: (side("BUY", c) + side("SHORT", c)) / 2   # equal money on each side, even if one name dropped out
        arms[arm] = dict(n=len(g), right=int(g["right"].sum()), gross=both("gross"), net=both("gross") - RULES["cost"],
                         from_open=both("from_open"), pnl=round(float(g["net"].sum()) * RULES["position"], 2), trades=rows)
    return dict(stocks=len(z), market=market, arms=arms)


def settle(get=bars, now: pd.Timestamp | None = None) -> list[str]:
    now, done = now or _now(), []
    todo = []
    for f in sorted(DIR.glob("*.inputs.json")):
        e = json.loads(f.read_text())
        out = DIR / f"{e['date']}.json"
        if e["version"] == VERSION and not out.exists() and now >= _at(e["date"], "16:15") and now - _at(e["date"], "16:00") < pd.Timedelta(days=55):
            todo.append((e, out))
    if not todo:
        return done
    names = sorted({t for e, _ in todo for t in e["stocks"]})
    b = get(names, "5d" if now - _at(todo[0][0]["date"], "16:00") < pd.Timedelta(days=2) else "60d")
    for e, out in todo:
        x = pd.DataFrame.from_dict(e["stocks"], orient="index", columns=["score", "sig", "beta"])
        t = day_table(b, e["date"])
        have = 0 if t is None else int(t.reindex(x.index)[["prev", "open", "entry", "exit"]].notna().all(axis=1).sum())
        if have < 0.9 * len(x):                                 # throttled: the next run tries again, for up to 55 days
            print(f"gap trade: {e['date']} has prices for {have} of {len(x)} stocks; waiting")
            continue
        _write(out, dict(date=e["date"], version=VERSION, frozen_at=e["frozen_at"], settled_at=now.isoformat(), **trades(x, t)))
        done.append(e["date"])
    return done


def replay(get=bars) -> int:
    """The same rules on recent days the rule was chosen with. Kept in one file, never added to the result."""
    s = pd.read_parquet(ARTIFACT_DIR / "horizon" / "oos.parquet", columns=["day", "ranked"])
    s = s[s.index.get_level_values("date") >= s.index.get_level_values("date").max() - pd.Timedelta(days=90)]
    x = _inputs(s)
    frozen = {f.name[:10] for f in DIR.glob("*.inputs.json")}
    b, days = get(sorted({t for v in x.values() for t in v.index}), "60d"), []
    for d, v in sorted(x.items()):
        t = day_table(b, d)
        if t is None or str(d.date()) in frozen or t.reindex(v.index).notna().all(axis=1).sum() < 0.9 * len(v):
            continue
        r = trades(v, t)
        for a in r["arms"].values():
            a.pop("trades")
        days.append(dict(date=str(d.date()), **r))
    _write(DIR / "replay.json", dict(version=VERSION, days=days))
    return len(days)


# ----------------------------------------------------------------------------------------------- the result
def tally(days: list[dict]) -> dict:
    out = {}
    for arm in ARMS:
        a = [d["arms"][arm] for d in days]
        net = np.array([x["net"] for x in a], float)
        n, sd = len(net), float(net.std(ddof=1)) if len(net) > 1 else 0.0
        out[arm] = dict(label=ARMS[arm], days=n, trades=sum(x["n"] for x in a), right=sum(x["right"] for x in a),
                        gross=float(np.mean([x["gross"] for x in a])) if n else None, net=float(net.mean()) if n else None,
                        from_open=float(np.mean([x["from_open"] for x in a])) if n else None,
                        t=float(net.mean() / sd * n ** .5) if n >= 10 and sd > 0 else None,
                        up_days=int((net > 0).sum()), pnl=round(sum(x["pnl"] for x in a), 2))
    return out


def verdict(g: dict) -> tuple[str, str]:
    """Fixed before the first day: what the result has to look like, and when."""
    n, net, t = g["days"], g["net"], g["t"]
    if n < EARLY:
        return "early", f"{n} of {ENOUGH} days. Nothing can be read from it yet; the first look is at {EARLY}."
    if t is not None and t <= -2:
        return "failed", f"After {n} days it loses money after costs by more than luck explains. It should be dropped."
    if n < ENOUGH:
        return "open", f"{n} of {ENOUGH} days: {'ahead' if net > 0 else 'behind'} after costs so far, which could still be luck."
    if net > 0 and t is not None and t >= 2:
        return "passed", f"After {n} days it makes money after costs by more than luck explains."
    return "failed", f"After {n} days it has not made money after costs by more than luck explains. It should be dropped."


def index() -> dict:
    """artifacts/gaptrade.json, what the Track record page shows."""
    days = [d for d in (json.loads(f.read_text()) for f in sorted(DIR.glob("????-??-??.json"))) if d["version"] == VERSION]
    frozen = sorted(f.name[:10] for f in DIR.glob("*.inputs.json"))
    rep = DIR / "replay.json"
    old = json.loads(rep.read_text())["days"] if rep.exists() else []
    total = tally(days)
    state, text = verdict(total["gap"])
    out = dict(version=VERSION, rules=RULES, early=EARLY, enough=ENOUGH, state=state, verdict=text, arms=total,
               waiting=[d for d in frozen if d not in {x["date"] for x in days}][-3:],
               days=[dict(date=d["date"], market=d["market"], frozen_at=d["frozen_at"], arms=d["arms"]) for d in reversed(days[-60:])],
               replay=dict(start=old[0]["date"], end=old[-1]["date"], arms=tally(old)) if old else None,
               generated_at=_now().isoformat())
    _write(ARTIFACT_DIR / "gaptrade.json", out)
    return out


def main(cmd: str) -> None:
    if cmd == "freeze":
        print("gap trade: inputs stored for", freeze() or "no session")
    elif cmd == "settle":
        print("gap trade: graded", settle() or "nothing new")
    elif cmd == "replay":
        print("gap trade: replayed", replay(), "past days")
    else:
        raise SystemExit("use freeze, settle or replay")
    print("gap trade:", index()["verdict"])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
