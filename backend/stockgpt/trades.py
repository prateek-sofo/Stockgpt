"""Trade tickets: for each way of trading (day trade, swing, position, LEAPS, shares) one plain order:
buy this, at this price or lower, sell at this price, stop at this price, be out by this date.

Every ticket rule is tested before it is shown. The test replays the rule on each past day with the
real daily bars that followed: the buy at the open, then for every session the open, high, low and close,
checking the stop first when a stop and a target fall in the same session (the worse case), and filling at
the open when the price gaps through a level.

What is measured and what is modelled
  * Share trades use recorded prices only.
  * There is no history of option prices in this project. An option's price on each past day is worked
    out with the Black-Scholes formula from the recorded stock price, the days left, and a volatility set
    to the stock's own 20-day realised volatility times IV_RATIO. The ratio was calibrated once against
    24 listed contracts (see IV_NOTE). Option results are therefore estimates; the app says so wherever
    it shows them. A round trip in an option is charged OPTION_COST of the price paid.
  * Puts are valued as calls on the mirrored price path, which is exact for small moves and close for
    the one-session holds they are used for.

How a rule is chosen: every combination in the strategy's grid of targets and stops is replayed; the one
with the best average result in the first half of the years is chosen; its result in the second half, which
played no part in the choice, is reported beside it. A strategy is offered only if the chosen rule passes
`gate`. The cost of the stop (the same target with no stop) is always published next to it.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from scipy.special import ndtr

from .config import ARTIFACT_DIR, SETTINGS

IV_RATIO = 1.15                   # option volatility / 20-day realised volatility
IV_NOTE = ("Median of 24 listed contracts on 14 Dec 2026 (last trade against the Black-Scholes price): 1.15. "
           "By time frame: about 1.16 for this week's contracts, 1.32 for two weeks, 1.13 for three months, 1.12 for a year.")
RATE = 0.04                       # yearly interest rate in the option formula
OPTION_COST = 0.03                # round trip, as a share of the price paid for the option
STOCK_COST = 0.001                # round trip in shares
MAX_STOP = 0.5                    # a share stop is never further than this below the price paid (a jumpy stock's normal moves can reach past zero)
YEAR = 252
NONE = float("inf")               # "no target" or "no stop" in a grid


@dataclass(frozen=True)
class Strategy:
    key: str
    label: str
    hold: str                     # the time frame as a person would say it
    days: int                     # sessions held at most
    kind: str                     # "option" or "shares"
    source: str                   # "model": the daily model's strongest and weakest; "rule": the steady-and-profitable rule
    targets: tuple
    stops: tuple
    moneyness: float = 1.0        # strike / price for a call (a put uses the mirror image)
    min_sessions: int = 0         # the contract must have at least this many sessions left when bought
    cycle: str = "weekly"         # which expiry dates exist: weekly, monthly, or leaps (January and June)
    what: str = ""
    pullback: float | None = None # trade only on days when the average stock fell at least this much over the past 5 sessions
    way: str = "up"               # "up", "down" or "both": which direction it makes money in

TOP_N = 50                        # ideas come only from the most traded stocks: beyond them most contracts barely trade (contracts.py)


DAY = Strategy("day", "Day trade", "today only", 1, "option", "model", (0.25, 0.5, 1.0), (0.3, 0.5),
               1.0, 3, "weekly", f"An option that expires this week or next, on the stocks the daily model ranks strongest and weakest among the {TOP_N} most traded. Bought at the open, sold by the close.", way="both")
# Swing trades are taken only after a market pullback. Short-term research (Dec 2026) found no stock-picking signal
# with an edge over 5 to 21 sessions that held in both halves of the record; the one effect that did hold was the
# rebound of steady, profitable companies after the whole market had fallen about 3% or more in a week.
# Monthly expiries: weekly ones two or three weeks out barely trade, even on the largest stocks.
SWING = Strategy("swing", "Swing", "about 2 weeks", 10, "option", "rule", (0.5, 1.0, 1.5), (0.5, 0.7),
                 1.0, 13, "monthly", f"A call at the current price, on steady and profitable companies among the {TOP_N} most traded. "
                 "Taken only after the market has fallen 3% or more in a week. Held up to 10 sessions.", pullback=-0.03)
POSITION = Strategy("position", "Position", "1 to 3 months", 63, "option", "rule", (0.5, 1.0, 1.5), (0.5, 0.7),
                    0.97, 66, "monthly", f"A call slightly in the money with a little over 3 months to expiry, on steady and profitable companies among the {TOP_N} most traded. Held up to 3 months.")
LEAPS = Strategy("leaps", "LEAPS", "about 1 year", 252, "option", "rule", (0.5, 1.0, 1.5), (0.5, 0.7),
                 0.88, 270, "leaps", f"A call well in the money with more than a year to expiry, on steady and profitable companies among the {TOP_N} most traded. Held up to 1 year.")
SHARES = Strategy("shares", "Shares", "about 1 year", 252, "shares", "rule", (1.0, 1.5, 2.0), (1.5, 2.0, 2.5),
                  what=f"The shares themselves of steady and profitable companies among the {TOP_N} most traded. Held up to 1 year. Target and stop are set in the stock's own normal yearly move.")
PUTS = Strategy("puts", "Falling stocks", "about 2 weeks", 10, "option", "weak", (0.5, 1.0, 1.5), (0.5, 0.7),
                1.0, 13, "monthly", f"A put at the current price on the jumpiest of the {TOP_N} most traded stocks with the weakest business numbers. It gains when the stock falls. Held up to 10 sessions.", way="down")
INDEX_UP = Strategy("index_up", "Index up", "about 1 week", 5, "shares", "fund", (1.0, 1.5, 2.0), (1.5, 2.0, 2.5),
                    what="Nasdaq 100 and S&P 500 funds at one, two and three times the index's daily move (QQQ, QLD, TQQQ, SPY, SSO, UPRO), bought after the index has fallen 3% or more in a week. "
                    "They are the same bet at different strengths: choose one, not all. Held up to 5 sessions.")
INDEX_DOWN = Strategy("index_down", "Index down", "about 1 week", 5, "shares", "fund", (1.0, 1.5, 2.0), (1.5, 2.0, 2.5),
                      what="Funds that gain when the Nasdaq 100 or S&P 500 falls, at one, two and three times its daily move (PSQ, QID, SQQQ, SH, SDS, SPXU), bought after a rise of 3% or more in a week "
                      "while the index is still below its 200-day average. The mirror image of Index up. Held up to 5 sessions.", way="down")
STRATEGIES = (DAY, SWING, POSITION, LEAPS, SHARES)       # every stock gets a plan for each of these
ALL = (INDEX_UP, INDEX_DOWN, *STRATEGIES[:2], PUTS, *STRATEGIES[2:])


# ------------------------------------------------------------------------------------------- pricing
def bs_call(s, k, t, sig):
    """Black-Scholes value of a call, on arrays. `t` in years; at t = 0 it is what the option is worth at expiry."""
    t = np.maximum(t, 1e-6)
    sd = sig * np.sqrt(t)
    d1 = (np.log(np.maximum(s, 1e-9) / k) + (RATE + sig * sig / 2) * t) / sd
    return s * ndtr(d1) - k * np.exp(-RATE * t) * ndtr(d1 - sd)


def price_option(s: float, k: float, t: float, sig: float, call: bool = True) -> float:
    """One option, plain numbers (used for the tickets)."""
    t = max(t, 1e-6)
    sd = sig * math.sqrt(t)
    d1 = (math.log(max(s, 1e-9) / k) + (RATE + sig * sig / 2) * t) / sd
    n = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    c = s * n(d1) - k * math.exp(-RATE * t) * n(d1 - sd)
    return c if call else c - s + k * math.exp(-RATE * t)


def solve_vol(prem: float, s: float, k: float, t: float, call: bool) -> float | None:
    """The yearly volatility at which the formula gives the quoted price; None when no sensible one does."""
    lo, hi = 0.03, 4.0
    if not price_option(s, k, t, lo, call) < prem < price_option(s, k, t, hi, call):
        return None
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if price_option(s, k, t, mid, call) < prem else (lo, mid)
    return (lo + hi) / 2


def implied_vol(daily_move) -> np.ndarray:
    return np.clip(np.asarray(daily_move, dtype=float) * math.sqrt(YEAR) * IV_RATIO, 0.08, 2.5)


def _third_friday(year: int, month: int) -> pd.Timestamp:
    d = pd.Timestamp(year=year, month=month, day=15)
    return d + pd.Timedelta(days=(4 - d.weekday()) % 7)


def expiry(day, min_sessions: int, cycle: str) -> pd.Timestamp:
    """The first expiry date of the given kind with at least `min_sessions` weekdays between the buy day and it."""
    day = pd.Timestamp(day).normalize()
    d0 = np.datetime64(day.date())

    def far_enough(f: pd.Timestamp) -> bool:
        return f > day and int(np.busday_count(d0, np.datetime64(f.date()))) >= min_sessions

    if cycle == "weekly":
        f = day + pd.Timedelta(days=(4 - day.weekday()) % 7)
        while not far_enough(f):
            f += pd.Timedelta(days=7)
        return f
    y, m = day.year, day.month
    for _ in range(60):
        if cycle == "monthly" or m in (1, 6):
            f = _third_friday(y, m)
            if far_enough(f):
                return f
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    raise ValueError("no expiry found")


def sessions_to(day, exp) -> int:
    """Sessions an option still trades, counting the buy day and the expiry day (weekdays; holidays ignored)."""
    return int(np.busday_count(np.datetime64(pd.Timestamp(day).date()), np.datetime64(pd.Timestamp(exp).date()))) + 1


def strike_near(x: float) -> float:
    """A strike on the usual grid near x. Listings differ by stock, so tickets say "or the closest listed"."""
    step = 0.5 if x < 25 else 1 if x < 50 else 2.5 if x < 100 else 5 if x < 250 else 10
    return max(step, round(x / step) * step)


# -------------------------------------------------------------------------------------------- replay
class Bars:
    """Daily open, high, low and close as date-by-ticker arrays."""

    def __init__(self, prices: pd.DataFrame):
        px = prices[["date", "ticker", "open", "high", "low", "close"]]
        w = {k: px.pivot(index="date", columns="ticker", values=k).sort_index() for k in ("open", "high", "low", "close")}
        self.dates = w["close"].index
        self.tickers = w["close"].columns
        self.a = {k: v.values.astype(np.float32) for k, v in w.items()}
        self._di = {d: i for i, d in enumerate(self.dates)}
        self._ti = {t: i for i, t in enumerate(self.tickers)}

    def locate(self, index: pd.MultiIndex) -> tuple[np.ndarray, np.ndarray]:
        i = np.array([self._di.get(d, -1) for d in index.get_level_values("date")], dtype=np.int64)
        j = np.array([self._ti.get(t, -1) for t in index.get_level_values("ticker")], dtype=np.int64)
        return i, j

    def windows(self, i: np.ndarray, j: np.ndarray, n: int):
        """For each (day, stock): the next n sessions' open/high/low/close as multiples of the first open.
        `ok` is False where the window runs past the data or has a missing bar."""
        ok = (i >= 0) & (j >= 0) & (i + n <= len(self.dates))
        rows = np.where(ok, i, 0)[:, None] + np.arange(n)[None, :]
        rows = np.minimum(rows, len(self.dates) - 1)
        cols = np.where(ok, j, 0)[:, None]
        o, h, l, c = (self.a[k][rows, cols].astype(np.float64) for k in ("open", "high", "low", "close"))
        with np.errstate(invalid="ignore", divide="ignore"):
            first = o[:, :1]
            ok &= (first[:, 0] > 0) & np.isfinite(o).all(1) & np.isfinite(h).all(1) & np.isfinite(l).all(1) & np.isfinite(c).all(1)
            first = np.where(first > 0, first, 1.0)
            return o / first, h / first, l / first, c / first, ok


def exits(vo, vh, vl, vc, target, stop):
    """Walk each row's sessions. `v*` are the position's value at each session's open, high, low and close
    as multiples of what was paid; `target` and `stop` are value levels per row (inf / -inf for none).
    Returns the value received, the reason (0 time ran out, 1 target, 2 stop) and the session index."""
    n = vo.shape[1]
    r = np.arange(len(vo))
    hs, ht = vl <= stop[:, None], vh >= target[:, None]
    a = np.where(hs.any(1), hs.argmax(1), n)
    b = np.where(ht.any(1), ht.argmax(1), n)
    ai, bi = np.minimum(a, n - 1), np.minimum(b, n - 1)
    opened_above = (a == b) & (b < n) & (vo[r, bi] >= target)      # gapped up through the target before any stop could trade
    stopped = (a <= b) & (a < n) & ~opened_above
    hit = (b < n) & ~stopped
    got = np.where(stopped, np.minimum(vo[r, ai], stop), np.where(hit, np.maximum(vo[r, bi], target), vc[:, -1]))
    why = np.where(stopped, 2, np.where(hit, 1, 0))
    when = np.where(stopped, a, np.where(hit, b, n - 1))
    return got, why, when


def replay(bars: Bars, s: Strategy, sel: pd.DataFrame, combos: list[tuple[float, float]], side=1, chunk_cells: int = 3_000_000) -> dict:
    """Replay strategy `s` on every (day, stock) row of `sel` for each (target, stop) pair.
    `side` is +1 (call or shares) or -1 (put), one number or one per row. Returns arrays per pair, aligned
    with `keep`, the positions in `sel` that had a full window of bars."""
    i, j = bars.locate(sel.index)
    vol = sel["vol"].values.astype(float)
    side = np.broadcast_to(np.asarray(side, dtype=float), (len(sel),))
    n = s.days
    dates = sel.index.get_level_values("date")
    if s.kind == "option":
        uniq = {d: sessions_to(d, expiry(d, s.min_sessions, s.cycle)) for d in dates.unique()}
        te = np.array([uniq[d] for d in dates], dtype=float)
    out = {c: ([], [], []) for c in combos}
    keep = []
    step = max(1, chunk_cells // n)
    for lo in range(0, len(sel), step):
        sl = slice(lo, lo + step)
        o, h, l, c, ok = bars.windows(i[sl], j[sl], n)
        ok &= np.isfinite(vol[sl]) & (vol[sl] > 0)
        if not ok.any():
            continue
        o, h, l, c = o[ok], h[ok], l[ok], c[ok]
        sd = side[sl][ok]
        short = sd < 0
        if short.any():                                    # a put is replayed as a call on the mirrored path
            m = short[:, None]
            o, h, l, c = (np.where(m, np.maximum(2 - x, 1e-6), x) for x in (o, l, h, c))
        v = vol[sl][ok]
        if s.kind == "option":
            iv = implied_vol(v)[:, None]
            t0 = te[sl][ok][:, None]
            k = np.arange(n)[None, :]
            paid = bs_call(1.0, s.moneyness, t0 / YEAR, iv)
            vo = bs_call(o, s.moneyness, (t0 - k) / YEAR, iv) / paid
            vh = bs_call(h, s.moneyness, (t0 - k - 0.5) / YEAR, iv) / paid
            vl = bs_call(l, s.moneyness, (t0 - k - 0.5) / YEAR, iv) / paid
            vc = bs_call(c[:, -1:], s.moneyness, (t0 - n) / YEAR, iv) / paid
            cost, unit, floor = OPTION_COST, np.ones(len(v)), -np.inf
        else:
            vo, vh, vl, vc = o, h, l, c[:, -1:]
            cost, unit, floor = STOCK_COST, v * math.sqrt(n), 1 - MAX_STOP      # target and stop in the stock's normal move over the hold
        keep.append(np.nonzero(ok)[0] + lo)
        for (tg, st) in combos:
            got, why, when = exits(vo, vh, vl, vc, 1 + tg * unit, np.maximum(1 - st * unit, floor if st != NONE else -np.inf))
            a, b, c_ = out[(tg, st)]
            a.append(np.maximum(got - 1 - cost, -1.0)), b.append(why.astype(np.int8)), c_.append(when.astype(np.int16))
    keep = np.concatenate(keep) if keep else np.zeros(0, dtype=np.int64)
    cat = lambda xs, dt: np.concatenate(xs) if xs else np.zeros(0, dtype=dt)
    return dict(keep=keep, dates=dates[keep], tickers=sel.index.get_level_values("ticker")[keep],
                res={c: dict(net=cat(v[0], float), why=cat(v[1], np.int8), when=cat(v[2], np.int16)) for c, v in out.items()})


# --------------------------------------------------------------------------------------------- record
def tally(net: np.ndarray, why: np.ndarray, when: np.ndarray, dates: pd.DatetimeIndex, min_year: int = 100) -> dict:
    """What a list of finished trades amounts to. `net` is the result of each as a share of the money put in."""
    if len(net) == 0:
        return dict(n=0)
    yrs = dates.year.values
    by = [(int(y), net[yrs == y]) for y in np.unique(yrs)]
    by = [(y, x) for y, x in by if len(x) >= min_year]
    years = [y for y, _ in by]
    half = years[: len(years) // 2]                       # the years a rule is chosen on; the rest are the check
    first, second = np.isin(yrs, half), np.isin(yrs, years[len(years) // 2:])
    worst = min(by, key=lambda p: p[1].mean()) if by else None
    return dict(n=int(len(net)), avg=float(net.mean()), win=float((net > 0).mean()), median=float(np.median(net)),
                p10=float(np.quantile(net, 0.1)), p90=float(np.quantile(net, 0.9)), worst=float(net.min()),
                target_hit=float((why == 1).mean()), stop_hit=float((why == 2).mean()), timed_out=float((why == 0).mean()),
                held=float((when + 1).mean()),
                first_half=float(net[first].mean()) if first.any() else None, second_half=float(net[second].mean()) if second.any() else None,
                first_years=[int(y) for y in half], second_years=[int(y) for y in years[len(years) // 2:]],
                years=len(years), up_years=int(sum(x.mean() > 0 for _, x in by)),
                worst_year=worst[0] if worst else None, worst_year_avg=float(worst[1].mean()) if worst else None,
                by_year=[dict(year=y, n=int(len(x)), avg=float(x.mean()), win=float((x > 0).mean())) for y, x in by])


MIN_TRADES, MIN_YEARS, UP_YEARS = 300, 4, 0.75


def gate(t: dict) -> tuple[bool, str | None]:
    """A ticket rule is offered only if its past trades made money on average, in both halves of the
    years, and in at least three of every four years."""
    if t.get("n", 0) < MIN_TRADES or t.get("years", 0) < MIN_YEARS:
        return False, "There are not yet enough finished trades over enough years to test this."
    pc = lambda x: f"{x * 100:+.1f}%"
    if t["avg"] <= 0:
        return False, f"Over {t['n']:,} past trades the average result was {pc(t['avg'])} per trade. It has to be above zero."
    for k, ys in (("first_half", t["first_years"]), ("second_half", t["second_years"])):
        if t[k] is None or t[k] <= 0:
            return False, (f"The average result was {pc(t['avg'])} per trade overall, but {pc(t[k] or 0)} for trades started in "
                           f"{ys[0]} to {ys[-1]}. It has to be above zero in both halves of the record.")
    if t["up_years"] < math.ceil(UP_YEARS * t["years"]):
        return False, (f"The average result was {pc(t['avg'])} per trade, but only {t['up_years']} of {t['years']} years made money. "
                       f"At least {math.ceil(UP_YEARS * t['years'])} are required.")
    return True, None


def confidence(t: dict, ok: bool) -> str:
    if not ok:
        return "failed"
    return "high" if t["win"] >= 0.60 and t["up_years"] >= t["years"] - 1 else "medium"


def _brief(t: dict) -> dict:
    return {k: t.get(k) for k in ("n", "avg", "win", "median", "p10", "p90", "target_hit", "stop_hit", "held", "years", "up_years")}


def choose(res: dict, dates, s: Strategy, min_year: int = 100) -> tuple[tuple[float, float], list[dict]]:
    """Tally every (target, stop) pair; choose among those with both a target and a stop on the first half of the years."""
    table, best, best_v = [], None, -np.inf
    for (tg, st), r in res.items():
        t = tally(r["net"], r["why"], r["when"], dates, min_year)
        if not t.get("n"):
            continue
        table.append(dict(target=None if tg == NONE else tg, stop=None if st == NONE else st, **{k: t[k] for k in (
            "n", "avg", "win", "p10", "target_hit", "stop_hit", "first_half", "second_half", "up_years", "years")}))
        v = t["first_half"] if t["first_half"] is not None else t["avg"]
        if tg != NONE and st != NONE and v > best_v:
            best, best_v = (tg, st), v
    if best is None:
        best = (s.targets[0], s.stops[-1])
    for row in table:
        row["chosen"] = (row["target"], row["stop"]) == best
    return best, table


def income(strategies: list[dict]) -> list[dict]:
    """For each strategy that passed: what it takes to average one dollar a week by following every ticket with
    the same stake. `stake` dollars per trade earn stake x avg per trade and there are `per_week` trades a week, so a
    dollar a week needs a stake of 1 / (avg x per_week). The money needed is that stake times the number of trades
    open at once: on an average day, and on the busiest day of the record."""
    rows = []
    for s in strategies:
        r, f = s["record"], s.get("flow")
        if not s["passes"] or not f or r["avg"] <= 0:
            continue
        stake = 1 / (r["avg"] * f["per_week"])
        rows.append(dict(key=s["key"], label=s["label"], hold=s["hold"], kind=s["kind"], confidence=s["confidence"], modelled=s["modelled"],
                         stake_per_dollar=stake, capital_avg_per_dollar=stake * f["avg_open"], capital_max_per_dollar=stake * f["max_open"],
                         trades_per_week=f["per_week"], avg_open=f["avg_open"], max_open=f["max_open"], win=r["win"], avg=r["avg"], p10=r["p10"],
                         held=r["held"], up_years=r["up_years"], years=r["years"], worst_year=r.get("worst_year"),
                         worst_year_per_dollar=(r["worst_year_avg"] / r["avg"]) if r.get("worst_year_avg") is not None else None,
                         condition=(s.get("condition") or {}).get("text")))
    return rows


# --------------------------------------------------------------------------------------------- ticket
def _level(price: float, strike: float, t: float, sig: float, call: bool, want: float) -> float | None:
    """The stock price at which the option is worth `want`, with `t` years left."""
    lo, hi = price * 0.2, price * 3.0
    f = lambda x: price_option(x, strike, t, sig, call) - want
    if (f(lo) > 0) == (f(hi) > 0):
        return None
    up = f(hi) > 0
    for _ in range(50):
        mid = (lo + hi) / 2
        if (f(mid) > 0) == up:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def ticket(s: Strategy, ticker: str, price: float, daily_move: float, day: pd.Timestamp, rule: tuple[float, float], side: int = 1,
           listed: dict | None = None) -> dict | None:
    """The order for one stock under one strategy, from the price before the open. With `listed` (a contract from
    contracts.py) the strike, expiry and price are the real ones instead of worked-out ones."""
    from .sessions import SESSION
    if not (price and price > 0 and daily_move and daily_move > 0):
        return None
    tg, st = rule
    exit_by = pd.Timestamp(day + (s.days - 1) * SESSION).normalize() if s.days > 1 else pd.Timestamp(day)
    base = dict(strategy=s.key, ticker=ticker, stock_price=price, buy_on=str(pd.Timestamp(day).date()), exit_by=str(exit_by.date()),
                target_pct=tg, reward_to_risk=tg / st)
    if s.kind == "shares":
        u = daily_move * math.sqrt(s.days)
        down = min(st * u, MAX_STOP)
        return dict(base, reward_to_risk=tg * u / down, action="Buy shares", instrument="shares", contract=f"{ticker} shares", unit="share", per=1,
                    buy_at=price, sell_at=price * (1 + tg * u), stop_at=price * (1 - down),
                    target_pct=tg * u, stop_pct=down, stock_target=price * (1 + tg * u), stock_stop=price * (1 - down),
                    risk=price * down, reward=price * tg * u, max_loss=price, source="last close")
    call = side > 0
    exp = expiry(day, s.min_sessions, s.cycle)
    te = sessions_to(day, exp)
    sig = float(implied_vol(daily_move))
    strike = strike_near(price * (s.moneyness if call else 2 - s.moneyness))
    prem = price_option(price, strike, te / YEAR, sig, call)
    extra = {}
    if listed:
        strike, exp, prem = float(listed["strike"]), pd.Timestamp(listed["expiry"]), float(listed["mid"])
        te = sessions_to(day, exp)
        sig = solve_vol(prem, price, strike, te / YEAR, call) or sig
        extra = dict(source="quote", volume=listed.get("volume"), open_interest=listed.get("open_interest"), spread_pct=listed.get("spread_pct"),
                     bid=listed.get("bid"), ask=listed.get("ask"), checked_at=listed.get("checked_at"))
    if prem < 0.05:
        return None
    mid_t = max(te - s.days / 2, 0.5) / YEAR                  # levels on the stock are quoted for the middle of the hold
    return dict(base, action="Buy call" if call else "Buy put", instrument="call" if call else "put", strike=strike, expiry=str(exp.date()),
                contract=f"{ticker} {exp.strftime('%b')} {exp.day} '{exp.strftime('%y')} ${strike:g} {'call' if call else 'put'}",
                unit="contract", per=100, buy_at=prem, sell_at=prem * (1 + tg), stop_at=prem * (1 - st), stop_pct=st, sessions_left=te,
                stock_target=_level(price, strike, mid_t, sig, call, prem * (1 + tg)), stock_stop=_level(price, strike, mid_t, sig, call, prem * (1 - st)),
                breakeven=strike + prem if call else strike - prem, implied_vol=sig,
                risk=prem * 100 * st, reward=prem * 100 * tg, max_loss=prem * 100, **{"source": "estimate", **extra})


# ---------------------------------------------------------------------------------------------- build
def _clean(o):
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else round(float(o), 5)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def _day_sides(ev: pd.DataFrame, k: int = 5) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The daily model's k strongest and k weakest tradable stocks, each day."""
    from .backtest import pick_sides
    x = ev[ev["liquid"] & ev["mu"].notna()]
    tops, bots = [], []
    for _, g in x.groupby(level="date", sort=True):
        if len(g) < 2 * k:
            continue
        t, b = pick_sides(g, k)
        tops.append(t), bots.append(b)
    cols = list(ev.columns)
    return (pd.concat(tops)[cols] if tops else x.iloc[:0]), (pd.concat(bots)[cols] if bots else x.iloc[:0])


def top_stocks(ev: pd.DataFrame) -> pd.DataFrame:
    """Each day's TOP_N tradable stocks by dollars traded over the 20 sessions before. `steady` marks the half that moves least."""
    x = ev[ev["liquid"]]
    x = x[x["log_adv20"].groupby(level="date").rank(ascending=False, method="first") <= TOP_N]
    return x.assign(steady=x["vol"].groupby(level="date").rank(pct=True) <= 0.5)


def up_rule(top: pd.DataFrame, cfg, n: int) -> pd.DataFrame:
    """The steady-and-profitable rule (picks.select) inside the most traded stocks: there, steady means the steadier half."""
    from . import picks
    x = top[top["steady"]]
    got = picks.select(x.assign(grp=1), replace(cfg, max_picks=n))
    return got.assign(grp=x["grp"].reindex(got.index))


def down_rule(top: pd.DataFrame, n: int) -> pd.DataFrame:
    """The mirror image: the jumpier half, worst business numbers first."""
    x = top[~top["steady"] & top["lt"].notna() & top["vol"].notna()]
    return x[x["lt"].groupby(level="date").rank(method="first") <= n]


def _recent(run: dict, rule, n: int = 12) -> list[dict]:
    r = run["res"][rule]
    order = np.argsort(run["dates"].values, kind="stable")[::-1][:n]
    words = {0: "time ran out", 1: "target reached", 2: "stopped out"}
    return [dict(date=str(run["dates"][i].date()), ticker=run["tickers"][i], result=float(r["net"][i]), how=words[int(r["why"][i])],
                 sessions=int(r["when"][i]) + 1) for i in order]


def build(ev: pd.DataFrame, tables: dict, market: dict | None = None, log=print, check=None, funds: pd.DataFrame | None = None) -> dict:
    """`check` looks up real contracts (contracts.Checker); without it option tickets stay estimates. `funds` is funds.load().
    Test every strategy's ticket rule, then write today's tickets (trades.json), each stock's plan for
    every time frame (plans/<letter>.json) and the grid of all stocks (plans/index.json)."""
    from . import contracts, funds as F, picks
    cfg = SETTINGS.picks
    n_ideas, spare = cfg.max_picks, cfg.max_picks + 10       # spare names take the place of those with no traded contract
    meta = tables["tickers"].set_index("ticker")
    bars = Bars(tables["prices"])
    day_all = ev.index.get_level_values("date")
    scan = day_all.max()
    today = ev[day_all == scan]
    top = top_stocks(ev)
    top_today = top[top.index.get_level_values("date") == scan]
    big = set(top_today.index.get_level_values("ticker"))
    rule_all, weak_all = up_rule(top, cfg, n_ideas), down_rule(top, n_ideas)
    rule_today, weak_today = up_rule(top_today, cfg, spare), down_rule(top_today, spare)
    longs_all, shorts_all = _day_sides(top)
    fund_bars = fund_sig = None
    if funds is not None and len(funds):
        fund_sig = F.signals(funds, scan)
        fund_bars = Bars(funds[funds["date"] < scan])
        before = tables["prices"].dropna(subset=["close"])["date"]
        if funds.loc[funds["date"] < scan, "date"].max() < before[before < scan].max():
            log("trades: the index-fund prices are a session behind, so no index orders today")
            fund_sig = fund_sig[fund_sig.index.get_level_values("date") < scan]
    name = lambda t: meta.at[t, "name"] if t in meta.index else t
    sector = lambda t: meta.at[t, "sector"] if t in meta.index else ""

    out = dict(for_date=str(scan.date()), made_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), market=market or {},
               assumptions=dict(iv_ratio=IV_RATIO, iv_note=IV_NOTE, option_cost=OPTION_COST, stock_cost=STOCK_COST, rate=RATE,
                                requirement=f"Offered only if past trades made money on average, in both halves of the record, and in at least {UP_YEARS * 100:.0f}% of the years.",
                                contracts=contracts.RULE_TEXT, top_n=TOP_N),
               strategies=[])
    plans: dict[str, dict] = {}
    grid: dict[str, dict] = {}
    rows_today = {t: r for (_, t), r in today.iterrows()}
    for (_, t), r in today[today["grp"].notna()].iterrows():
        price = float(r["prev_close"]) if pd.notna(r.get("prev_close")) else None
        plans[t] = dict(ticker=t, as_of=str(scan.date()), price=price, daily_move=float(r["vol"]) if pd.notna(r["vol"]) else None,
                        group=int(r["grp"]), liquid=bool(r["liquid"]), plans=[])
        if t in big:
            grid[t] = dict(t=t, n=name(t), s=sector(t), p=price, g=int(r["grp"]))

    for s in ALL:
        fund = s.source == "fund"
        if fund and fund_bars is None:
            continue
        log(f"trades: {s.label}, replaying")
        use = fund_bars if fund else bars
        combos = [(tg, st) for tg in (*s.targets, NONE) for st in (*s.stops, NONE)]
        if s.source == "model":
            sel = pd.concat([longs_all, shorts_all])
            side = np.r_[np.ones(len(longs_all)), -np.ones(len(shorts_all))]
        elif fund:
            mine = fund_sig[fund_sig["way"] == s.way]
            sel, side = mine[mine["on"]], 1
        elif s.source == "weak":
            sel, side = weak_all, -1
        else:
            sel, side = rule_all, 1
        cond = None
        if fund:
            today_f = mine[mine.index.get_level_values("date") == scan]
            moves = {F.FAMILIES[b]["name"]: float(g["index_ret5"].iloc[0]) for b, g in today_f.groupby("base")}
            n_days, all_days = sel.index.get_level_values("date").nunique(), mine.index.get_level_values("date").nunique()
            cond = dict(active=bool(today_f["on"].any()), threshold=-F.MOVE if s.way == "up" else F.MOVE, days=n_days, share_of_days=n_days / max(all_days, 1),
                        now=(min if s.way == "up" else max)(moves.values()) if moves else None, waiting="a 3% fall" if s.way == "up" else "a rally inside a falling market",
                        text=("Trades only when the index has fallen 3% or more over the past 5 sessions." if s.way == "up" else
                              "Trades only when the index has risen 3% or more over the past 5 sessions and is still below its 200-day average."))
        if s.pullback is not None:
            sel = sel[sel["mkt_ret5"] < s.pullback]
            now = float(today["mkt_ret5"].iloc[0]) if len(today) and pd.notna(today["mkt_ret5"].iloc[0]) else None
            n_days, all_days = sel.index.get_level_values("date").nunique(), rule_all.index.get_level_values("date").nunique()
            cond = dict(active=bool(now is not None and now < s.pullback), threshold=s.pullback, now=now, days=n_days, share_of_days=n_days / max(all_days, 1),
                        text=f"Trades only when the average stock has fallen {abs(s.pullback) * 100:.0f}% or more over the past 5 sessions.")
        few = 30 if cond is not None else 100           # a conditional strategy has fewer trades in a year
        run = replay(use, s, sel, combos, side)
        rule, table = choose(run["res"], run["dates"], s, few)
        res = run["res"][rule]
        rec = tally(res["net"], res["why"], res["when"], run["dates"], few)
        ok, why_not = gate(rec)
        conf = confidence(rec, ok)
        flow = None
        if len(run["dates"]):
            i0, _ = use.locate(pd.MultiIndex.from_arrays([run["dates"], run["tickers"]], names=["date", "ticker"]))
            span = int(i0.max() - i0.min() + 1)
            diff = np.zeros(span + s.days + 2)
            np.add.at(diff, i0 - i0.min(), 1)
            np.add.at(diff, i0 - i0.min() + res["when"].astype(np.int64) + 1, -1)
            held_now = np.cumsum(diff)[:span]
            flow = dict(per_week=len(i0) / span * 5, avg_open=float(held_now.mean()), max_open=int(held_now.max()))
        bare = run["res"][(rule[0], NONE)]
        no_stop = _brief(tally(bare["net"], bare["why"], bare["when"], run["dates"]))
        hold = run["res"][(NONE, NONE)]
        no_exit = _brief(tally(hold["net"], hold["why"], hold["when"], run["dates"]))
        sides = None
        if s.source == "model":
            sd = np.asarray(side)[run["keep"]]
            sides = {k: _brief(tally(res["net"][m], res["why"][m], res["when"][m], run["dates"][m]))
                     for k, m in (("calls", sd > 0), ("puts", sd < 0))}

        # how the same ticket did on every tradable stock, by how steady the stock is (a sample of days for long holds)
        groups: dict[int, dict] = {}
        options_big = s.kind == "option"
        if s.source == "rule":
            every = max(1, s.days // 12)
            ds = day_all.unique().sort_values()[::every]
            src = top if options_big else ev[ev["liquid"]]
            pool = src[src["grp"].notna() & src.index.get_level_values("date").isin(ds) & ((src["mkt_ret5"] < s.pullback) if s.pullback is not None else True)]
            g_run = replay(bars, s, pool, [rule])
            g_res, g_grp = g_run["res"][rule], pool["grp"].values[g_run["keep"]]
            for g in sorted(set(g_grp.astype(int))):
                m = g_grp == g
                t = tally(g_res["net"][m], g_res["why"][m], g_res["when"][m], g_run["dates"][m])
                groups[g] = dict(_brief(t), passes=gate(t)[0], worst_year=t.get("worst_year"), worst_year_avg=t.get("worst_year_avg"))

        skipped: list[dict] = []

        def card(t: str, r: pd.Series, sd: int, record: dict, real: bool = False) -> dict | None:
            price = float(r["prev_close"]) if pd.notna(r.get("prev_close")) else None
            move = float(r["vol"]) if pd.notna(r["vol"]) else 0.0
            tk = ticket(s, t, price, move, scan, rule, sd)
            if tk and real and check is not None and s.kind == "option":
                found, why = check(t, tk["instrument"], tk["strike"], tk["expiry"], scan)
                if not found:
                    skipped.append(dict(ticker=t, name=name(t), action=tk["action"], why=why))
                    return None
                tk = ticket(s, t, price, move, scan, rule, sd, found)
            if tk and fund:
                return dict(tk, name=F.NAMES[t], sector="Index fund", group=None, confidence=conf, record=_brief(record))
            return tk and dict(tk, name=name(t), sector=sector(t), group=int(r["grp"]) if pd.notna(r["grp"]) else None,
                               confidence=conf, record=_brief(record))

        if s.source == "model":
            L = longs_all[longs_all.index.get_level_values("date") == scan]
            S_ = shorts_all[shorts_all.index.get_level_values("date") == scan]
            cand = [(t, r, 1, sides["calls"]) for (_, t), r in L.iterrows()] + [(t, r, -1, sides["puts"]) for (_, t), r in S_.iterrows()]
        elif fund:
            def own(t: str) -> dict:                               # each fund's own record, next to the pooled one that decides
                m = np.asarray(run["tickers"]) == t
                return tally(res["net"][m], res["why"][m], res["when"][m], run["dates"][m], 10)
            cand = [(t, r, 1, own(t)) for (_, t), r in today_f[today_f["on"]].iterrows()]
        elif s.source == "weak":
            cand = [(t, r, -1, rec) for (_, t), r in weak_today.sort_values("lt").iterrows()]
        else:
            cand = [(t, r, 1, rec) for (_, t), r in rule_today.iterrows()] if cond is None or cond["active"] else []
        most = len(cand) if s.source in ("model", "fund") else n_ideas
        cards = []
        for x in cand:
            if len(cards) == most:
                break
            c = card(*x, real=True)
            if c:
                cards.append(c)
        chosen = {c["ticker"]: c for c in cards}

        why_fail = why_not
        dropped = {x["ticker"]: x["why"] for x in skipped}
        for t, p in (plans.items() if s in STRATEGIES else ()):
            row = dict(strategy=s.key, label=s.label, hold=s.hold, confidence=conf)
            if t in chosen:
                row.update(status="trade" if ok else "watch", action=chosen[t]["action"], ticket=chosen[t], record=chosen[t]["record"],
                           reason=("One of today's ideas for this time frame." if ok else
                                   f"The rule picks it today, but the rule has not passed its test. {why_fail}"))
            elif t in dropped:
                row.update(status="none", action="No trade", ticket=None, record=None, reason=dropped[t])
            elif s.kind == "option" and t not in big:
                row.update(status="none", action="No trade", ticket=None, record=None,
                           reason=f"Options are shown only for the {TOP_N} most traded stocks. Beyond them, most contracts trade too little to get a fair price.")
            elif s.source == "model":
                row.update(status="none", action="No trade", ticket=None, record=None,
                           reason=f"The daily model ranks it neither among the 5 strongest nor the 5 weakest of the {TOP_N} most traded stocks today.")
            else:
                g = groups.get(p["group"])
                if not p["liquid"]:
                    row.update(status="none", action="No trade", ticket=None, record=None, reason="Too thinly traded: the test covers only stocks that trade in size.")
                elif cond is not None and not cond["active"]:
                    row.update(status="none", action="No trade", ticket=None, record=None,
                               reason=(f"Waiting for a market pullback. {cond['text']} The past 5 sessions: "
                                       f"{(cond['now'] or 0) * 100:+.1f}%."))
                elif g and g["passes"] and ok:
                    tk = card(t, rows_today[t], 1, g)
                    row.update(status="watch" if tk else "none", action=tk["action"] if tk else "No trade", ticket=tk, record=_brief(g),
                               reason=(f"Not one of today's {cfg.max_picks} picks, but the same ticket on stocks this steady made money in "
                                       f"{g['win'] * 100:.0f} of 100 past trades, {g['avg'] * 100:+.1f}% on average."))
                else:
                    row.update(status="none", action="No trade", ticket=None, record=_brief(g) if g else None,
                               reason=(why_fail if not ok else
                                       f"The same ticket on stocks that move as much as this one averaged {g['avg'] * 100:+.1f}% per trade and did not pass the test."
                                       if g else "No record for stocks like this."))
            p["plans"].append(row)
            if t in grid:
                a = row["action"]
                code = "C" if a == "Buy call" else "P" if a == "Buy put" else "S" if a == "Buy shares" else "-"
                # a ticket from a rule that failed its test is on the stock's page for reference, never in the grid
                grid[t][s.key] = code if row["status"] == "trade" else code.lower() if row["status"] == "watch" and ok else "-"

        out["strategies"].append(dict(
            key=s.key, label=s.label, hold=s.hold, days=s.days, kind=s.kind, what=s.what, modelled=s.kind == "option",
            rule=dict(target=rule[0], stop=rule[1], unit="of the price paid" if s.kind == "option" else "normal moves of the stock over the hold"),
            passes=ok, confidence=conf, why_not=why_not, way=s.way, skipped=skipped, condition=cond, flow=flow, record=rec, no_stop=no_stop, no_exit=no_exit, sides=sides,
            groups=[dict(group=g, name=picks.GROUPS[g], **v) for g, v in groups.items()], tested=table,
            since=str(run["dates"].min().date()) if len(run["dates"]) else None, through=str(run["dates"].max().date()) if len(run["dates"]) else None,
            ideas=cards if ok else [], watch=[] if ok else cards, recent=_recent(run, rule) if len(run["dates"]) else []))
        log(f"trades: {s.label}: target {rule[0]}, stop {rule[1]}, {rec.get('n', 0):,} trades, avg {rec.get('avg', 0) * 100:+.1f}%, "
            f"made money {rec.get('win', 0) * 100:.0f}%, {'passes' if ok else 'fails'}")

    out["income"] = income(out["strategies"])
    out = _clean(out)
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    (ARTIFACT_DIR / "trades.json").write_text(json.dumps(out, separators=(",", ":")))
    issued = ARTIFACT_DIR / "trades_issued"                # a dated copy of the tickets as first shown
    issued.mkdir(exist_ok=True)
    if not (issued / f"{out['for_date']}.json").exists():
        (issued / f"{out['for_date']}.json").write_text(json.dumps(dict(
            for_date=out["for_date"], made_at=out["made_at"],
            tickets={s["key"]: [{k: c.get(k) for k in ("ticker", "action", "contract", "buy_at", "sell_at", "stop_at", "exit_by")} for c in s["ideas"]]
                     for s in out["strategies"]})))
    pdir = ARTIFACT_DIR / "plans"
    pdir.mkdir(exist_ok=True)
    shards: dict[str, dict] = {}
    for t, p in plans.items():
        shards.setdefault(t[0] if t[0].isalpha() else "0", {})[t] = _clean(p)
    for k, v in shards.items():
        (pdir / f"{k}.json").write_text(json.dumps(v, separators=(",", ":")))
    keys = [s.key for s in STRATEGIES]
    (pdir / "index.json").write_text(json.dumps(_clean(dict(
        for_date=out["for_date"], strategies=[dict(key=s.key, label=s.label, hold=s.hold) for s in STRATEGIES],
        rows=sorted(grid.values(), key=lambda r: (-sum(r.get(k, "-") != "-" for k in keys), r["t"])))), separators=(",", ":")))
    log("trades: " + ", ".join(f"{len(s['ideas'])} for {s['label']}" + ("" if s["passes"] else " (test not passed)") for s in out["strategies"])
        + f"; {len(plans):,} stock plans")
    return out
