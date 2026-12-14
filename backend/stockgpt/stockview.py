"""Everything the stock page says, in one answer: the recommendation, why, the facts, the risks, what
analysts say and what insiders and big holders have done.

It joins two stored things: the model's short- and long-term read of the stock (picks.py, written with
each scan) and the street data (sources/street.py, fetched from Yahoo and kept for a day). Every sentence
is produced by a fixed rule from a number, so the same inputs always give the same words.
"""
from __future__ import annotations

import json
from datetime import date

from .config import ARTIFACT_DIR


def _money(v: float | None) -> str:
    if v is None:
        return "an undisclosed amount"
    a = abs(v)
    return f"${a / 1e9:.1f} billion" if a >= 1e9 else f"${a / 1e6:.1f} million" if a >= 1e6 else f"${a / 1e3:.0f} thousand" if a >= 1e3 else f"${a:.0f}"


def _view(symbol: str) -> dict | None:
    f = ARTIFACT_DIR / "views" / f"{symbol[0] if symbol[0].isalpha() else '0'}.json"
    return json.loads(f.read_text()).get(symbol) if f.exists() else None


def verdict(view: dict | None) -> dict:
    """One word and one sentence. Buy only when a call clears the confidence bar."""
    if not view or not (view.get("week") or view.get("quarter")):
        return dict(label="No view", tone="info", line="The model does not follow this stock closely enough to give a view. The facts below still apply.")
    w, q = view.get("week") or {}, view.get("quarter") or {}
    def said(x):
        m = x.get("measured") or {}
        return f"calls scored like this one gained {m['gained'] * 100:.0f}% of the time ({m['n']:,} past cases)" if m.get("gained") is not None else ""
    if not view.get("liquid", True) and (w.get("pick") or q.get("pick") or "Likely to rise" in (w.get("label"), q.get("label"))):
        return dict(label="Leans up", tone="good", line="The evidence leans up, but the stock trades too thinly for the model to recommend it. " + said(w or q).capitalize() + ".")
    if w.get("pick") and q.get("pick"):
        return dict(label="Buy", tone="good", line=f"High confidence for both the coming week and the next three months. Over a week, {said(w)}.")
    if w.get("pick"):
        return dict(label="Buy for the week", tone="good", line=f"High confidence for the coming week: {said(w)}. The three-month read is “{(q.get('label') or 'no view').lower()}”.")
    if q.get("pick"):
        return dict(label="Buy to hold", tone="good", line=f"High confidence for the next three months: {said(q)}. The one-week read is “{(w.get('label') or 'no view').lower()}”.")
    labels = {w.get("label"), q.get("label")}
    if "Likely to struggle" in labels and not labels & {"Leans up", "Likely to rise"}:
        return dict(label="Avoid for now", tone="bad", line=f"The evidence points down: {said(w if w.get('label') == 'Likely to struggle' else q)}.")
    if labels & {"Leans up", "Likely to rise"} and not labels & {"Likely to struggle", "Leans down"}:
        return dict(label="Watch", tone="info", line="The evidence leans up but does not clear the confidence bar, so this is not a recommendation.")
    return dict(label="No clear edge", tone="info", line="Nothing in the evidence separates this stock from the average one right now. That is the usual state for most stocks.")


def analysts_read(a: dict | None) -> dict | None:
    if not a:
        return None
    lines, tone = [], "info"
    if a.get("buy") is not None and a.get("count"):
        lines.append(f"{a['buy']} of {a['count']} analysts rate it a buy, {a['hold']} say hold and {a['sell']} say sell.")
        tone = "good" if a["buy_share"] >= 0.7 else "bad" if a["buy_share"] <= 0.3 else "info"
        was = a.get("buy_share_3m_ago")
        if was is not None and abs(a["buy_share"] - was) >= 0.08:
            lines.append(f"Three months ago {was * 100:.0f}% said buy; now {a['buy_share'] * 100:.0f}% do. Analysts have turned {'more positive' if a['buy_share'] > was else 'more cautious'}.")
    if a.get("target_mean") and a.get("price"):
        up = a["upside"]
        lines.append(f"Their average price target is ${a['target_mean']:,.2f}, which is {abs(up) * 100:.0f}% {'above' if up >= 0 else 'below'} the current price"
                     + (f" (targets range from ${a['target_low']:,.0f} to ${a['target_high']:,.0f})." if a.get("target_low") and a.get("target_high") else "."))
    recent = [c for c in a.get("changes", []) if c.get("action") in ("up", "down")][:6]
    ups, downs = sum(c["action"] == "up" for c in recent), sum(c["action"] == "down" for c in recent)
    if ups or downs:
        lines.append(f"Among the latest rating changes: {ups} upgrade{'s' if ups != 1 else ''}, {downs} downgrade{'s' if downs != 1 else ''}.")
    return dict(tone=tone, lines=lines, note="Analysts work for banks and research firms. Their targets are opinions and have tended to run above what stocks go on to do, so read the direction of change more than the level.")


def insiders_read(i: dict | None) -> dict | None:
    if not i:
        return None
    lines, tone = [], "info"
    if i["buys"]:
        lines.append(f"{i['buyers']} insider{'s' if i['buyers'] != 1 else ''} bought shares with their own money in the past six months ({i['buys']} purchase{'s' if i['buys'] != 1 else ''}, {_money(i['buy_value'])}).")
        tone = "good" if i["buyers"] >= 2 or (i["buy_value"] or 0) >= 1e6 else "info"
    else:
        lines.append("No insider bought shares on the open market in the past six months.")
    if i["sells"]:
        lines.append(f"{i['sellers']} insider{'s' if i['sellers'] != 1 else ''} sold ({i['sells']} sale{'s' if i['sells'] != 1 else ''}, {_money(i['sell_value'])}).")
        if not i["buys"] and i["sellers"] >= 4 and (i["sell_value"] or 0) >= 20e6:
            tone = "watch"
    return dict(tone=tone, lines=lines, note="Insiders are officers and directors, who must report every trade to the SEC. They sell for many reasons (taxes, a house, diversification) but buy for one, so purchases say more than sales. Share awards and option exercises are pay, not a view.")


def holders_read(h: dict | None) -> dict | None:
    if not h:
        return None
    lines = []
    if h.get("institutions_pct") is not None:
        lines.append(f"Funds and other institutions hold {h['institutions_pct'] * 100:.0f}% of the shares" + (f"; insiders hold {h['insiders_pct'] * 100:.1f}%." if h.get("insiders_pct") is not None else "."))
    movers = [x for x in h.get("top", []) if x.get("change") is not None and abs(x["change"]) >= 0.05][:3]
    for x in movers:
        lines.append(f"{x['notable'] or x['name']} {'added' if x['change'] > 0 else 'cut'} {abs(x['change']) * 100:.0f}% {'to' if x['change'] > 0 else 'from'} its holding (reported {x['as_of']}).")
    known = [x for x in h.get("top", []) if x.get("notable") and x not in movers]
    for x in known[:2]:
        lines.append(f"{x['notable']} is among the ten largest holders ({(x['pct_held'] or 0) * 100:.1f}% of the company).")
    return dict(tone="info", lines=lines, note="Large funds report their holdings once a quarter, up to 45 days late, so this is where they stood, not what they did this week. Trades by members of Congress are not in this data.")


def facts_read(f: dict | None) -> list[dict]:
    if not f:
        return []
    out = []
    def add(label, value, text, tone="info"):
        out.append(dict(label=label, value=value, text=text, tone=tone))
    if f.get("market_cap"):
        m = f["market_cap"]
        add("Company size", _money(m), "A very large company." if m >= 200e9 else "A large company." if m >= 10e9 else "A mid-sized company." if m >= 2e9 else "A small company; small companies move more and trade less easily.")
    if f.get("revenue_growth") is not None:
        g = f["revenue_growth"]
        add("Sales growth", f"{g * 100:+.0f}%", "Sales against the same quarter a year earlier.", "good" if g > 0.08 else "bad" if g < -0.02 else "info")
    if f.get("profit_margin") is not None:
        p = f["profit_margin"]
        add("Profit per $1 of sales", f"{p * 100:.0f} cents", "What is left after every cost." if p > 0 else "The company is losing money.", "good" if p > 0.12 else "bad" if p < 0 else "info")
    if f.get("pe"):
        add("Price for $1 of yearly profit", f"${f['pe']:.0f}", "The price-to-earnings ratio. The market average is usually around $20; higher means investors expect fast growth.", "watch" if f["pe"] > 45 else "info")
    elif f.get("profit_margin") is not None and f["profit_margin"] < 0:
        add("Price for $1 of yearly profit", "none", "There is no profit to compare the price with.", "watch")
    if f.get("debt_to_equity") is not None:
        d = f["debt_to_equity"] / 100
        add("Debt", f"${d:.2f} per $1 of equity", "What it owes against what its owners have put in and kept in." , "watch" if d > 2 else "info")
    if f.get("dividend_yield"):
        add("Dividend", f"{f['dividend_yield'] * 100:.1f}% a year", "Cash paid to shareholders each year, as a share of the price.")
    if f.get("short_pct_float") is not None:
        s = f["short_pct_float"]
        add("Bets against it", f"{s * 100:.1f}% of shares", "Shares borrowed and sold by investors betting on a fall." + (" This is high." if s > 0.1 else ""), "watch" if s > 0.1 else "info")
    if f.get("next_earnings"):
        add("Next earnings report", f["next_earnings"], "The day the company publishes its results. Often the biggest move of the quarter.")
    return out


def street_risks(s: dict | None) -> list[dict]:
    out = []
    if not s:
        return out
    f, a, i = s.get("facts") or {}, s.get("analysts") or {}, s.get("insiders") or {}
    if f.get("next_earnings"):
        try:
            days = (date.fromisoformat(f["next_earnings"]) - date.today()).days
            if 0 <= days <= 14:
                out.append(dict(level="high" if days <= 7 else "medium", text=f"Earnings are due on {f['next_earnings']} ({days} day{'s' if days != 1 else ''} away). The result can move the stock sharply either way."))
        except ValueError:
            pass
    if f.get("short_pct_float") and f["short_pct_float"] > 0.10:
        out.append(dict(level="medium", text=f"{f['short_pct_float'] * 100:.0f}% of the tradable shares are sold short: many investors are betting on a fall."))
    if f.get("pe") and f["pe"] > 45:
        out.append(dict(level="medium", text=f"Investors pay ${f['pe']:.0f} for each $1 of yearly profit. A price this high leaves little room for a disappointing quarter."))
    if f.get("profit_margin") is not None and f["profit_margin"] < 0:
        out.append(dict(level="medium", text="The company is not profitable, so its price rests on expectations rather than earnings."))
    if f.get("debt_to_equity") and f["debt_to_equity"] > 200:
        out.append(dict(level="medium", text=f"Debt is {f['debt_to_equity'] / 100:.1f} times shareholders' equity, which hurts more when interest rates are high or sales fall."))
    downs = sum(c.get("action") == "down" for c in (a.get("changes") or [])[:8])
    if downs >= 3:
        out.append(dict(level="medium", text=f"{downs} of the latest analyst rating changes were downgrades."))
    if a.get("upside") is not None and a["upside"] < -0.05:
        out.append(dict(level="medium", text=f"The price is {abs(a['upside']) * 100:.0f}% above the average analyst target."))
    if i and not i.get("buys") and i.get("sellers", 0) >= 4 and (i.get("sell_value") or 0) >= 20e6:
        out.append(dict(level="low", text=f"{i['sellers']} insiders sold {_money(i['sell_value'])} of stock in six months and none bought."))
    return out


def compose(symbol: str, offline: bool = False) -> dict:
    from .sources import street
    symbol = symbol.upper()
    view = _view(symbol)
    s = street.get(symbol, offline=offline)
    risks = street_risks(s)
    for h in ("week", "quarter"):
        for r in ((view or {}).get(h) or {}).get("risks", []):
            if r["text"] not in {x["text"] for x in risks} and not (r["text"].startswith("The company reports earnings") and any("Earnings are due" in x["text"] for x in risks)):
                risks.append(dict(r, horizon=h))
    order = {"high": 0, "medium": 1, "low": 2}
    risks.sort(key=lambda r: order.get(r["level"], 3))
    s = s or {}
    return dict(ticker=symbol, verdict=verdict(view), view=view, risks=risks,
                analysts=dict(data=s.get("analysts"), read=analysts_read(s.get("analysts"))),
                insiders=dict(data=s.get("insiders"), read=insiders_read(s.get("insiders"))),
                holders=dict(data=s.get("holders"), read=holders_read(s.get("holders"))),
                facts=facts_read(s.get("facts")), about=(s.get("facts") or {}).get("about"),
                street_as_of=s.get("fetched_at"), street_source=s.get("source"))
