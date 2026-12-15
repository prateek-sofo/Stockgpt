"""What other people think and do about a stock: Wall Street analysts, company insiders, big holders.

One call per stock to Yahoo Finance's public company pages (through yfinance), kept on disk for a day:

  analysts   how many analysts say buy / hold / sell, how that changed over three months, their price
             targets, and the latest rating changes with the firm's name and date
  insiders   each reported trade by an officer or director in the past six months (SEC Form 4 data as
             Yahoo republishes it): who, role, bought or sold, shares, dollar value, date
  holders    the largest institutions holding the stock and how much each added or cut last quarter
  facts      valuation, growth, margins, debt, short interest, next earnings date, what the company does

Everything is a reported fact with its date. Nothing here is used to rank stocks: there is no history
of analyst ratings on file to test them against, so the stock page shows them as context.

    python -m stockgpt.sources.street NVDA AAPL      # fetch and print
    python -m stockgpt.sources.street --picks        # prefetch for today's picks
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
from datetime import datetime, timezone

from ..config import ARTIFACT_DIR

DIR = ARTIFACT_DIR / "street"
TTL_H = 20.0
# Investors whose moves people follow. Matched against 13F holder names as Yahoo reports them.
NOTABLE = {"berkshire hathaway": "Warren Buffett's Berkshire Hathaway", "scion asset": "Michael Burry's Scion",
           "pershing square": "Bill Ackman's Pershing Square", "bridgewater": "Ray Dalio's Bridgewater",
           "ark invest": "Cathie Wood's ARK", "renaissance technologies": "Renaissance Technologies",
           "tiger global": "Tiger Global", "soros fund": "Soros Fund Management", "appaloosa": "David Tepper's Appaloosa",
           "third point": "Dan Loeb's Third Point", "icahn": "Carl Icahn", "baupost": "Seth Klarman's Baupost",
           "duquesne": "Stanley Druckenmiller's Duquesne", "greenlight": "David Einhorn's Greenlight",
           "citadel": "Citadel", "elliott": "Elliott Management", "coatue": "Coatue", "norges bank": "Norway's wealth fund"}


def _f(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _d(v) -> str | None:
    try:
        import pandas as pd
        t = pd.Timestamp(v)
        return None if pd.isna(t) else str(t.date())
    except Exception:
        return None


def _try(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _kind(text: str, value) -> str:
    """Bought with own money, sold, or something that says little (grants, option exercises, gifts)."""
    t = (text or "").lower()
    if "purchase" in t or re.search(r"\bbuy\b|\bbought\b", t):
        return "buy"
    if "sale" in t or "sold" in t:
        return "sell"
    if "award" in t or "grant" in t:
        return "award"
    if "exercise" in t or "conversion" in t:
        return "exercise"
    if "gift" in t:
        return "gift"
    return "other"


def _analysts(t, info: dict) -> dict | None:
    rec = _try(lambda: t.recommendations)
    trend = []
    if rec is not None and len(rec):
        for r in rec.to_dict("records"):
            n = {k: int(r.get(k) or 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")}
            trend.append(dict(period=str(r.get("period")), buy=n["strongBuy"] + n["buy"], hold=n["hold"],
                              sell=n["sell"] + n["strongSell"], strong_buy=n["strongBuy"], strong_sell=n["strongSell"]))
    now = next((x for x in trend if x["period"] == "0m"), trend[0] if trend else None)
    ago = next((x for x in trend if x["period"] == "-3m"), None)
    tg = _try(lambda: t.analyst_price_targets, {}) or {}
    price = _f(tg.get("current")) or _f(info.get("currentPrice"))
    mean = _f(tg.get("mean")) or _f(info.get("targetMeanPrice"))
    changes = []
    ud = _try(lambda: t.upgrades_downgrades)
    if ud is not None and len(ud):
        for when, r in ud.head(12).iterrows():
            changes.append(dict(date=_d(when), firm=str(r.get("Firm") or ""), to=str(r.get("ToGrade") or ""),
                                was=str(r.get("FromGrade") or ""), action=str(r.get("Action") or ""),
                                target=_f(r.get("currentPriceTarget")) or None, target_was=_f(r.get("priorPriceTarget")) or None))
    if not now and mean is None and not changes:
        return None
    total = (now["buy"] + now["hold"] + now["sell"]) if now else 0
    return dict(count=total or (int(info["numberOfAnalystOpinions"]) if info.get("numberOfAnalystOpinions") else 0),
                buy=now["buy"] if now else None, hold=now["hold"] if now else None, sell=now["sell"] if now else None,
                buy_share=(now["buy"] / total) if total else None,
                buy_share_3m_ago=(ago["buy"] / (ago["buy"] + ago["hold"] + ago["sell"])) if ago and (ago["buy"] + ago["hold"] + ago["sell"]) else None,
                consensus=str(info.get("recommendationKey") or "").replace("_", " ") or None,
                target_mean=mean, target_high=_f(tg.get("high")), target_low=_f(tg.get("low")), target_median=_f(tg.get("median")),
                price=price, upside=(mean / price - 1) if mean and price else None,
                trend=trend, changes=changes)


def _insiders(t) -> dict | None:
    import pandas as pd
    tx = _try(lambda: t.insider_transactions)
    rows = []
    if tx is not None and len(tx):
        cutoff = pd.Timestamp.now().normalize() - pd.Timedelta(days=185)
        for r in tx.to_dict("records"):
            when = pd.Timestamp(r.get("Start Date")) if r.get("Start Date") is not None else None
            if when is None or pd.isna(when) or when < cutoff:
                continue
            kind = _kind(str(r.get("Text") or ""), r.get("Value"))
            rows.append(dict(date=str(when.date()), name=str(r.get("Insider") or "").title(), role=str(r.get("Position") or ""),
                             kind=kind, shares=_f(r.get("Shares")), value=_f(r.get("Value")) or None,
                             text=str(r.get("Text") or "")))
    if not rows:
        return None
    buys = [r for r in rows if r["kind"] == "buy"]
    sells = [r for r in rows if r["kind"] == "sell"]
    return dict(months=6, buys=len(buys), sells=len(sells), buyers=len({r["name"] for r in buys}), sellers=len({r["name"] for r in sells}),
                buy_value=sum(r["value"] or 0 for r in buys), sell_value=sum(r["value"] or 0 for r in sells),
                trades=sorted(rows, key=lambda r: r["date"], reverse=True)[:25])


def _holders(t, info: dict) -> dict | None:
    ih = _try(lambda: t.institutional_holders)
    top = []
    if ih is not None and len(ih):
        for r in ih.head(10).to_dict("records"):
            name = str(r.get("Holder") or "")
            known = next((v for k, v in NOTABLE.items() if k in name.lower()), None)
            top.append(dict(name=name, notable=known, pct_held=_f(r.get("pctHeld")), change=_f(r.get("pctChange")),
                            value=_f(r.get("Value")), as_of=_d(r.get("Date Reported"))))
    pi, pn = _f(info.get("heldPercentInstitutions")), _f(info.get("heldPercentInsiders"))
    if not top and pi is None:
        return None
    return dict(institutions_pct=pi, insiders_pct=pn, top=top)


def _facts(t, info: dict) -> dict:
    cal = _try(lambda: t.calendar, {}) or {}
    ed = cal.get("Earnings Date") or []
    keys = dict(market_cap="marketCap", pe="trailingPE", forward_pe="forwardPE", revenue_growth="revenueGrowth",
                earnings_growth="earningsGrowth", profit_margin="profitMargins", debt_to_equity="debtToEquity",
                short_pct_float="shortPercentOfFloat", beta="beta", week52_high="fiftyTwoWeekHigh", week52_low="fiftyTwoWeekLow",
                free_cashflow="freeCashflow", total_cash="totalCash", total_debt="totalDebt")
    out = {k: _f(info.get(v)) for k, v in keys.items()}
    dy = _f(info.get("dividendYield"))
    out["dividend_yield"] = dy / 100 if dy is not None else None      # Yahoo reports it in percent
    out["next_earnings"] = _d(ed[0]) if ed else None
    out["about"] = (info.get("longBusinessSummary") or "")[:600] or None
    out["industry"] = info.get("industry")
    return out


def fetch(symbol: str) -> dict:
    import yfinance as yf
    t = yf.Ticker(symbol.upper().replace(".", "-"))
    info = _try(lambda: t.info, {}) or {}
    return dict(ticker=symbol.upper(), fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                source="Yahoo Finance company pages (analyst ratings, SEC Form 4 insider trades, 13F holders)",
                analysts=_analysts(t, info), insiders=_insiders(t), holders=_holders(t, info), facts=_facts(t, info))


def fresh(symbol: str, max_age_h: float = TTL_H) -> bool:
    """True when the stored copy is recent enough that get() would not call Yahoo."""
    f = DIR / f"{symbol.upper()}.json"
    try:
        return (time.time() - f.stat().st_mtime) < max_age_h * 3600
    except OSError:
        return False


def get(symbol: str, max_age_h: float = TTL_H, offline: bool = False) -> dict | None:
    """The stored copy if it is fresh; otherwise fetch and store. If the fetch fails, the stored copy
    (with its own date) is returned instead of nothing."""
    symbol = symbol.upper()
    f = DIR / f"{symbol}.json"
    old = json.loads(f.read_text()) if f.exists() else None
    if old and (offline or (time.time() - f.stat().st_mtime) < max_age_h * 3600):
        return old
    if offline:
        return None
    new = None
    for attempt in range(2):                           # Yahoo throttles bursts: one more try after a pause
        try:
            new = fetch(symbol)
        except Exception:
            new = None
        if new and any(new.get(k) for k in ("analysts", "insiders", "holders")):
            break
        time.sleep(2.5)
    if new is None:
        return old
    if not any(new.get(k) for k in ("analysts", "insiders", "holders")):
        return old or new
    DIR.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(new, separators=(",", ":")))
    return new


def prefetch(symbols: list[str], pause_s: float = 0.6) -> int:
    n = 0
    for s in symbols:
        got = get(s)
        if got and any(got.get(k) for k in ("analysts", "insiders", "holders")):
            n += 1
        time.sleep(pause_s)
    return n


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--picks"]:
        p = ARTIFACT_DIR / "picks.json"
        hz = json.loads(p.read_text()).get("horizons", {}).values() if p.exists() else []
        syms = list(dict.fromkeys(x["ticker"] for h in hz for k in ("picks", "watch", "avoid") for x in h.get(k, [])))
        t = ARTIFACT_DIR / "trades.json"                 # and for every stock with a trade ticket today
        for st in (json.loads(t.read_text()).get("strategies", []) if t.exists() else []):
            syms += [c["ticker"] for c in st.get("ideas", []) + st.get("watch", [])]
        syms = list(dict.fromkeys(syms))
        print(f"street: {prefetch(syms)} of {len(syms)} stocks fetched")
    else:
        for s in args:
            d = fetch(s)
            a, i = d["analysts"] or {}, d["insiders"] or {}
            print(s, "analysts:", a.get("buy"), a.get("hold"), a.get("sell"), "target", a.get("target_mean"),
                  "| insiders 6m: buys", i.get("buys"), "sells", i.get("sells"))
