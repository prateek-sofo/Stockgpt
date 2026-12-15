"""Strong signals for one stock, in plain words: what insiders, big holders, analysts and the news did.

These are shown next to a trade ticket; they do not change it. There is no history of analyst calls or
insider trades on file to test them against, so they are reported as facts with their dates, strongest
first, never as a score. Everything is read from files already stored (sources.street, the ticker tracker);
nothing here calls another site.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from .config import ARTIFACT_DIR

BIG_BUY = 250_000          # insider open-market buying worth calling out, in dollars
BIG_SELL = 5_000_000
RECENT_DAYS = 45


def _money(v: float) -> str:
    return f"${v / 1e9:.1f} billion" if v >= 1e9 else f"${v / 1e6:.1f} million" if v >= 1e6 else f"${v / 1e3:.0f},000" if v >= 1e3 else f"${v:.0f}"


def _load(path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _insiders(d: dict | None) -> list[dict]:
    if not d:
        return []
    out = []
    buys, sells = d.get("buys") or 0, d.get("sells") or 0
    bv, sv = d.get("buy_value") or 0, d.get("sell_value") or 0
    last = next((t["date"] for t in d.get("trades", []) if t.get("kind") == "buy"), None)
    if buys and bv >= BIG_BUY:
        out.append(dict(kind="insider", tone="good", weight=3, date=last,
                        text=f"{d.get('buyers') or buys} insider{'s' if (d.get('buyers') or buys) != 1 else ''} bought {_money(bv)} of shares on the open market in the past 6 months."))
    elif buys:
        out.append(dict(kind="insider", tone="good", weight=1, date=last,
                        text=f"An insider bought shares on the open market in the past 6 months ({_money(bv)})." if bv else "An insider bought shares on the open market in the past 6 months."))
    if not buys and sells and sv >= BIG_SELL:
        out.append(dict(kind="insider", tone="watch", weight=1, date=None,
                        text=f"{d.get('sellers') or sells} insiders sold {_money(sv)} in the past 6 months and none bought. Insiders sell for many reasons, so this says less than a purchase would."))
    return out


def _holders(d: dict | None) -> list[dict]:
    out = []
    for h in (d or {}).get("top", [])[:10]:
        ch = h.get("change")
        if ch is None or abs(ch) < 0.08:
            continue
        known = f" ({h['notable']})" if h.get("notable") else ""
        out.append(dict(kind="holder", tone="good" if ch > 0 else "watch", weight=2 if h.get("notable") or abs(ch) >= 0.15 else 1, date=h.get("as_of"),
                        text=f"{h['name']}{known}, one of the largest holders, {'added' if ch > 0 else 'cut'} {abs(ch) * 100:.0f}% {'to' if ch > 0 else 'from'} its holding (reported {h.get('as_of')})."))
    return sorted(out, key=lambda s: -s["weight"])[:2]


def _analysts(d: dict | None, today: date) -> list[dict]:
    if not d:
        return []
    out = []
    since = str(today - timedelta(days=RECENT_DAYS))
    recent = [c for c in d.get("changes", []) if (c.get("date") or "") >= since]
    ups = [c for c in recent if c.get("action") == "up"]
    downs = [c for c in recent if c.get("action") == "down"]
    if ups:
        c = ups[0]
        out.append(dict(kind="analyst", tone="good", weight=3, date=c["date"],
                        text=f"{c['firm']} upgraded it to {c['to']}" + (f" from {c['was']}" if c.get("was") else "") + (f", and {len(ups) - 1} other firm{'s' if len(ups) > 2 else ''} upgraded too" if len(ups) > 1 else "") + f" ({c['date']})."))
    if downs:
        c = downs[0]
        out.append(dict(kind="analyst", tone="bad", weight=3, date=c["date"],
                        text=f"{c['firm']} downgraded it to {c['to']}" + (f" from {c['was']}" if c.get("was") else "") + (f", and {len(downs) - 1} more did the same" if len(downs) > 1 else "") + f" ({c['date']})."))
    moved = [c for c in recent if c.get("target") and c.get("target_was")]
    raised, cut = sum(c["target"] > c["target_was"] for c in moved), sum(c["target"] < c["target_was"] for c in moved)
    if len(moved) >= 3 and raised >= 0.75 * len(moved):
        out.append(dict(kind="analyst", tone="good", weight=2, date=moved[0]["date"], text=f"{raised} of {len(moved)} analysts who updated in the past {RECENT_DAYS} days raised their price target."))
    elif len(moved) >= 3 and cut >= 0.75 * len(moved):
        out.append(dict(kind="analyst", tone="bad", weight=2, date=moved[0]["date"], text=f"{cut} of {len(moved)} analysts who updated in the past {RECENT_DAYS} days cut their price target."))
    up, n = d.get("upside"), d.get("count") or 0
    if up is not None and n >= 5 and abs(up) >= 0.15:
        out.append(dict(kind="analyst", tone="good" if up > 0 else "bad", weight=1, date=None,
                        text=f"The average price target of {n} analysts is {abs(up) * 100:.0f}% {'above' if up > 0 else 'below'} the current price."))
    share, was = d.get("buy_share"), d.get("buy_share_3m_ago")
    if share is not None and n >= 5 and (share >= 0.8 or share <= 0.2):
        out.append(dict(kind="analyst", tone="good" if share >= 0.8 else "bad", weight=1, date=None,
                        text=f"{round(share * n)} of {n} analysts rate it a buy" + (f" (it was {was * 100:.0f}% three months ago)." if was is not None and abs(share - was) >= 0.1 else ".")))
    return out


def _news(light: dict | None, facts: dict | None, today: date, hold_days: int | None) -> list[dict]:
    out = []
    for p in ((light or {}).get("summary") or {}).get("points", []):
        if p.get("tone") in ("good", "bad"):
            out.append(dict(kind="news", tone=p["tone"], weight=2, date=None, text=p["text"]))
    nxt = (facts or {}).get("next_earnings")
    if nxt:
        try:
            gap = (date.fromisoformat(nxt[:10]) - today).days
        except ValueError:
            gap = None
        if gap is not None and 0 <= gap <= 14:
            out.append(dict(kind="earnings", tone="watch", weight=3, date=nxt[:10],
                            text=f"It reports earnings on {nxt[:10]}, {gap} day{'s' if gap != 1 else ''} away. That is usually the biggest one-day move of the quarter, in either direction."))
    return out


def for_symbol(sym: str, today: date | None = None, top: int = 6) -> list[dict]:
    """Up to `top` signals for one stock, strongest first, from what is stored. Empty when nothing stands out."""
    sym = sym.upper()
    today = today or date.today()
    street = _load(ARTIFACT_DIR / "street" / f"{sym}.json") or {}
    shard = _load(ARTIFACT_DIR / "light" / f"{sym[0] if sym[0].isalpha() else '0'}.json") or {}
    rows = (_insiders(street.get("insiders")) + _analysts(street.get("analysts"), today) + _holders(street.get("holders"))
            + _news(shard.get(sym), street.get("facts"), today, None))
    rows.sort(key=lambda s: (-s["weight"], s["tone"] != "good"))
    return [dict(kind=s["kind"], tone=s["tone"], text=s["text"], date=s["date"], strong=s["weight"] >= 3) for s in rows[:top]]


def checked(sym: str) -> str | None:
    """When the analyst, insider and holder data for this stock was last fetched; None if never."""
    d = _load(ARTIFACT_DIR / "street" / f"{sym.upper()}.json")
    return (d or {}).get("fetched_at")
