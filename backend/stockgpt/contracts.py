"""Is there a real, traded contract behind an option idea?

An option ticket is worked out from a formula, so it can name a contract nobody trades: a wide gap between the
buying and selling price then costs far more than the rule was tested with. Before a ticket is shown, the
listed contracts near its strike are looked up, and the ticket is moved to the closest one that
  * changed hands at least MIN_VOLUME times in the session,
  * has at least MIN_OPEN contracts held open,
  * has a gap between bid and ask of at most MAX_SPREAD of the price.
With none, the ticket is dropped and the reason is kept.

The limits come from a look at 162 chains on 16 Dec 2026: three-month contracts met them on about half of the 50
most traded stocks and on almost none beyond the 200th, which is why trades.py draws option ideas from the top 50.

Chains are recorded once a day at about 15:15 New York time (`record`, run by infra/aws/intraday.sh), because the scans run after the
close and before the open, when quotes are wide or missing. A record is used for up to MAX_AGE days; with none, the chain is read live.
"""
from __future__ import annotations

import json
import time

import pandas as pd

from .config import ARTIFACT_DIR

MIN_VOLUME, MIN_OPEN, MAX_SPREAD = 20, 500, 0.10
STRIKE_ROOM = 0.04                 # how far a listed strike may be from the one the rule asks for
MAX_AGE = 4                        # days a saved check stays good (covers a long weekend)
RULE_TEXT = (f"A contract is shown only if it traded at least {MIN_VOLUME} times in the session, has {MIN_OPEN} or more held open, "
             f"and its bid and ask are within {MAX_SPREAD * 100:.0f}% of each other.")


def fits(r: dict) -> bool:
    return (r.get("volume") or 0) >= MIN_VOLUME and (r.get("open_interest") or 0) >= MIN_OPEN \
        and r.get("spread_pct") is not None and 0 <= r["spread_pct"] <= MAX_SPREAD


def find(chain: dict, instrument: str, strike: float, expiry: str, day) -> tuple[dict | None, str | None]:
    """The contract to use, or why there is none."""
    wait, late = (pd.Timestamp(expiry) - pd.Timestamp(day)).days, (pd.Timestamp(chain["expiry"]) - pd.Timestamp(expiry)).days
    if late < 0 or late > 7 + wait / 2:
        return None, "No contract is listed near the expiry date the rule needs."
    side = chain["calls" if instrument == "call" else "puts"]
    near = [r for r in side if abs(r["strike"] / strike - 1) <= STRIKE_ROOM]
    if not near:
        return None, "No contract is listed near the price the rule needs."
    good = [r for r in near if fits(r)]
    if good:
        return dict(min(good, key=lambda r: abs(r["strike"] - strike)), expiry=chain["expiry"]), None
    b = max(near, key=lambda r: (r.get("open_interest") or 0, r.get("volume") or 0))
    gap = f"a {b['spread_pct'] * 100:.0f}% gap between bid and ask" if b.get("spread_pct") is not None else "no two-sided price"
    return None, f"Too thinly traded: the busiest contract near that price traded {b.get('volume') or 0:,} times, with {b.get('open_interest') or 0:,} held open and {gap}."


def _file():
    return ARTIFACT_DIR / "contract_chains.json"


def _read() -> dict:
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}


class Checker:
    """Finds a ticket's contract in the chains recorded during market hours, or live when none is on file."""

    def __init__(self, chain=None, now: pd.Timestamp | None = None, pause: float = 0.35):
        from . import live
        self.chain, self.pause = chain or live.option_chain, pause
        self.now = now or pd.Timestamp.now(tz="UTC").tz_localize(None)
        self.saved = {k: v for k, v in _read().items() if self.now - pd.Timestamp(v["at"]) <= pd.Timedelta(days=MAX_AGE)}
        self.seen: dict = {}

    def __call__(self, ticker: str, instrument: str, strike: float, expiry: str, day) -> tuple[dict | None, str | None]:
        key = f"{ticker}|{expiry}"
        if key in self.saved:
            got = self.saved[key]
            found, why = find(got, instrument, strike, expiry, day)
            return found and dict(found, checked_at=got["at"]), why
        if key not in self.seen:
            try:
                self.seen[key] = self.chain(ticker, expiry, 400)
            except Exception:
                self.seen[key] = None
            time.sleep(self.pause)
        got = self.seen[key]
        if not got or not any(r.get("bid") and r.get("ask") for r in got["calls"] + got["puts"]):
            return None, "Its trading volume could not be checked, so no contract is shown."
        found, why = find(got, instrument, strike, expiry, day)
        return found and dict(found, checked_at=self.now.isoformat(timespec="seconds")), why


def record(now: pd.Timestamp | None = None, chain=None, names: list[str] | None = None, force: bool = False, pause: float = 0.35) -> int:
    """Once a trading day, late in the session: store the chains the next session's tickets can need. Volume is then
    nearly complete and quotes are tight; minutes after the close they are not. Returns how many chains were stored."""
    from . import live, trades
    from .sessions import SESSION
    from .sources.snapshots import liquid_tickers
    now = now or pd.Timestamp.now(tz="America/New_York")
    late = now.weekday() < 5 and now.hour == 15 and now.minute >= 15
    today, old = str(now.date()), _read()
    utc = now.tz_convert("UTC").tz_localize(None)
    if not force and (not late or any(v.get("day") == today for v in old.values())):
        return 0
    nxt = pd.Timestamp(now.date()) + SESSION
    exps = sorted({str(trades.expiry(d, s.min_sessions, s.cycle).date()) for d in (pd.Timestamp(now.date()), nxt) for s in trades.ALL if s.kind == "option"})
    new = {}
    for t in names or liquid_tickers(trades.TOP_N + 15):           # a few spare: the ranking moves from day to day
        for e in exps:
            try:
                c = (chain or live.option_chain)(t, e, 400)
            except Exception:
                c = None
            time.sleep(pause)
            if not c or not c.get("spot") or not any(r.get("bid") and r.get("ask") for r in c["calls"] + c["puts"]):
                continue
            near = lambda rows: [{k: r.get(k) for k in ("strike", "bid", "ask", "mid", "volume", "open_interest", "spread_pct")}
                                 for r in rows if 0.75 <= r["strike"] / c["spot"] <= 1.25]
            new[f"{t}|{e}"] = dict(at=utc.isoformat(timespec="seconds"), day=today, expiry=c["expiry"], spot=c["spot"], calls=near(c["calls"]), puts=near(c["puts"]))
    if new:
        keep = {k: v for k, v in old.items() if utc - pd.Timestamp(v["at"]) <= pd.Timedelta(days=MAX_AGE)}
        tmp = _file().with_suffix(".tmp")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({**keep, **new}, separators=(",", ":")))
        tmp.replace(_file())
    return len(new)


if __name__ == "__main__":
    import sys
    print(f"option chains stored: {record(force='--force' in sys.argv)}")
