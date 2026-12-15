"""The forward test: a paper account that follows the trade tickets from the day it starts.

Nothing here looks back. The account starts with START_CASH of pretend money, buys the tickets the
trade desk shows (trades.json) at the prices quoted at that moment, and from then on a monitor
marks every position against live prices and applies each ticket's own exits: sell at the target, get out
at the stop, close on the exit date. Every fill, mark and decision is written down with its time and where
the price came from, so the weekly result is what would have happened to someone who followed the desk.

The monitor is a fixed set of rules, the same ones that were tested. It cuts a loss when the stop is
reached and takes a gain when the target is reached. It does not add risk to catch up with a weekly
target: no test supports that, and it says so in its notes.

On top of the rules sits the AI desk (desk.py): five Claude agents that meet at each scan and through the
trading day. They can only lower risk (close early, raise a stop, pass on a ticket). Whatever they close or
skip is still followed on paper to the rule's own exit ("shadow"), so the account shows what their judgment
added or cost against the rules alone. With no API key the account runs on the rules only.

Money is split between the ways of trading by PLAN. Each strategy holds at most SLOTS positions, each
bought with an equal share of that strategy's money; options are bought in whole contracts.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone

import pandas as pd

from .config import ARTIFACT_DIR

START_CASH = 100_000.0
PLAN = {"shares": 0.50, "leaps": 0.20, "position": 0.15, "swing": 0.10}     # the rest stays in cash
SLOTS = 5
FEE = 0.65                         # per option contract, each way
STALE_S = 600                      # live marks are refreshed at most this often
_lock = threading.Lock()


def _file():
    return ARTIFACT_DIR / "paper" / "account.json"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def load() -> dict | None:
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return None


def _save(a: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(a, separators=(",", ":")))
    tmp.replace(f)


def _new(now: datetime) -> dict:
    return dict(started_at=now.isoformat(timespec="seconds"), start_cash=START_CASH, cash=START_CASH, plan=PLAN, slots=SLOTS,
                positions=[], closed=[], equity=[], events=[], entered=[], next_id=1, spy_start=None, marked_at=None)


def _event(a: dict, now: datetime, kind: str, text: str, role: str = "trader", **more) -> None:
    a["events"].insert(0, dict(time=now.isoformat(timespec="seconds"), kind=kind, role=role, text=text, **more))
    del a["events"][400:]


# ---------------------------------------------------------------------------------------------- prices
def _option_price(p: dict, option_quote, side: str) -> tuple[float | None, str]:
    """What the contract can be traded at now. Buying pays the ask, selling gets the bid; with no two-sided
    quote (market closed, thin contract) the last trade is used and labelled."""
    q = None
    try:
        q = option_quote(p["ticker"], p["expiry"], p["strike"], "C" if p["instrument"] == "call" else "P")
    except Exception:
        q = None
    if not q:
        return None, "no quote"
    bid, ask, last = q.get("bid"), q.get("ask"), q.get("last")
    if bid and ask:
        return (ask if side == "buy" else bid if side == "sell" else (bid + ask) / 2), ("ask" if side == "buy" else "bid" if side == "sell" else "bid/ask midpoint")
    if last:
        return last, "last trade"
    return None, "no quote"


def _model_price(p: dict, stock: float | None, today: pd.Timestamp) -> float | None:
    """The option's worked-out price when no quote is available (trades.price_option)."""
    from . import trades
    if not stock or not p.get("implied_vol"):
        return None
    left = max(trades.sessions_to(today, pd.Timestamp(p["expiry"])), 0)
    return trades.price_option(stock, p["strike"], left / trades.YEAR, p["implied_vol"], p["instrument"] == "call")


def _mark(p: dict, stocks: dict, option_quote, today: pd.Timestamp, side: str = "mark") -> tuple[float | None, str]:
    q = stocks.get(p["ticker"]) or {}
    spot = q.get("price")
    if p["instrument"] == "shares":
        return (spot, "live price") if spot else (None, "no quote")
    px, src = _option_price(p, option_quote, side)
    if px:
        return px, src
    est = _model_price(p, spot, today)
    return (est, "estimate from the stock price") if est else (None, "no quote")


# ------------------------------------------------------------------------------------------------ step
def _shadow(a: dict, p: dict, kind: str, price: float, now: datetime, reason: str) -> None:
    """Keep following, on paper only, a position the AI desk closed or skipped, to the exit its rule would have
    taken. kind: close (sold early), stop (sold at a stop the desk raised), skip (ticket not bought)."""
    a.setdefault("shadow", []).append(dict(p, kind=kind, desk_price=price, desk_time=now.isoformat(timespec="seconds"), desk_reason=reason,
                                           stop=p.get("rule_stop", p["stop"]), rule_price=price, done=False))
    del a["shadow"][:-200]


def _shadow_effect(x: dict) -> float:
    """Dollars the desk's decision added (+) or cost (-) against the rule, so far or at the rule's exit."""
    return (x["desk_price"] - x["rule_price"]) * x["qty"] * x["per"]


def _close(a: dict, p: dict, price: float, src: str, reason: str, now: datetime, by: str = "trader") -> None:
    fee = FEE * p["qty"] if p["instrument"] != "shares" else 0.0
    got = price * p["qty"] * p["per"] - fee
    pnl = got - p["cost"]
    a["cash"] += got
    a["positions"].remove(p)
    a["closed"].insert(0, dict(p, exit_time=now.isoformat(timespec="seconds"), exit_price=price, exit_source=src, reason=reason, pnl=pnl, ret=pnl / p["cost"]))
    _event(a, now, "sell", f"Sold {p['qty']} {p['contract']} at ${price:,.2f} ({src}): {reason}. Result {pnl:+,.0f} dollars ({pnl / p['cost'] * 100:+.0f}%).",
           role=by, ticker=p["ticker"], strategy=p["strategy"])


def _equity(a: dict) -> float:
    return a["cash"] + sum((p.get("last_price") or p["entry_price"]) * p["qty"] * p["per"] for p in a["positions"])


def _briefing(a: dict, ideas: dict, today: pd.Timestamp, fresh: bool) -> dict:
    """Everything the AI desk is given: facts already on file, nothing else."""
    from . import signals
    eq = _equity(a)
    sig = lambda t: [dict(text=g["text"], tone=g["tone"], date=g["date"], strong=g["strong"]) for g in signals.for_symbol(t, today.date(), top=5)]
    strategies = []
    for k, s in ideas.items():
        r = s.get("record") or {}
        strategies.append(dict(key=k, label=s["label"], hold=s.get("hold"), passed_its_test=bool(s.get("passes")), confidence=s.get("confidence"),
                               why_not=s.get("why_not"), condition=s.get("condition"), option_prices_are_estimates=s.get("kind") == "option",
                               record={x: r.get(x) for x in ("n", "win", "avg", "median", "p10", "worst", "target_hit", "stop_hit", "timed_out", "held", "up_years", "years", "worst_year", "worst_year_avg") if x in r},
                               plan_share_of_account=a["plan"].get(k)))
    positions = []
    for p in a["positions"]:
        px = p.get("last_price") or p["entry_price"]
        positions.append(dict(id=p["id"], strategy=p["strategy"], ticker=p["ticker"], contract=p["contract"], quantity=p["qty"], cost_dollars=round(p["cost"]),
                              bought=p["entry_date"], entry_price=p["entry_price"], entry_price_source=p["entry_source"], price_now=px,
                              price_now_source=p.get("last_source"), result_pct=round((px / p["entry_price"] - 1) * 100, 1),
                              value_dollars=round(px * p["qty"] * p["per"]), target=round(p["target"], 2), stop=round(p["stop"], 2),
                              stop_raised_by_desk=("rule_stop" in p), exit_by=p["exit_by"],
                              sessions_left=int(pd.bdate_range(today, pd.Timestamp(p["exit_by"])).size) - 1, signals=sig(p["ticker"])))
    new = []
    if fresh:
        for k in a["plan"]:
            s = ideas.get(k) or {}
            if s.get("passes"):
                new += [dict(strategy=k, ticker=c["ticker"], contract=c["contract"], ticket_price=c["buy_at"], exit_by=c["exit_by"],
                             already_held_in_this_strategy=any(p["ticker"] == c["ticker"] and p["strategy"] == k for p in a["positions"]),
                             signals=sig(c["ticker"])) for c in s.get("ideas", [])]
    wk = weeks(a)
    done = [x for x in a.get("shadow", [])]
    return dict(today=str(today.date()), account=dict(started=a["started_at"][:10], start_dollars=a["start_cash"], value_dollars=round(eq), cash_dollars=round(a["cash"]),
                                                      result_pct=round((eq / a["start_cash"] - 1) * 100, 2), positions_per_strategy=a["slots"]),
                week=wk[0] if wk else None, strategies=strategies, positions=positions, new_tickets=new,
                rule_checks=[dict(role=n["role"], text=n["text"]) for n in notes(a, ideas, today)],
                recent_closed=[dict(contract=c["contract"], reason=c["reason"], result_dollars=round(c["pnl"]), when=c["exit_time"][:10]) for c in a["closed"][:8]],
                desk_score_so_far=dict(decisions=len(done), dollars_against_the_rules=round(sum(_shadow_effect(x) for x in done))))


def _meeting(a: dict, ideas: dict, today: pd.Timestamp, now: datetime, stocks: dict, option_quote, fresh: bool, meet) -> dict:
    """Hold one AI desk meeting and carry out what the portfolio manager decided, within the fixed limits:
    close a position, raise a stop, or pass on a new ticket. Returns the tickets to pass on."""
    stamp = now.isoformat(timespec="seconds")
    try:
        m = meet(_briefing(a, ideas, today, fresh))
    except Exception as e:                       # the account never stops because the desk could not meet
        m = dict(model=None, reports={}, errors={"desk": type(e).__name__}, decision=None, cost_usd=0.0)
    veto, done, refused = {}, [], []
    open_ = {p["id"]: p for p in a["positions"]}
    tickets = {(k, c["ticker"]) for k, s in ideas.items() if s.get("passes") for c in s.get("ideas", [])} if fresh else set()
    for act in (m.get("decision") or {}).get("actions", []):
        kind, why = act.get("action"), (act.get("reason") or "").strip()
        p = open_.get(act.get("position_id"))
        if kind == "close" and p is not None and p in a["positions"]:
            px, src = _mark(p, stocks, option_quote, today, "sell")
            if px is None:
                refused.append(dict(act, refused="no price to sell at right now"))
                continue
            _shadow(a, p, "close", px, now, why)
            _close(a, p, px, src, f"the AI desk closed it early. {why}", now, by="pm")
            a["events"][0]["ai"] = True
            done.append(dict(act, contract=p["contract"], price=px))
        elif kind == "tighten_stop" and p is not None and p in a["positions"]:
            new, px = act.get("new_stop"), p.get("last_price") or p["entry_price"]
            if not new or not (p["stop"] < new < px):
                refused.append(dict(act, refused="a stop can only be raised, and must stay below the current price"))
                continue
            p.setdefault("rule_stop", p["stop"])
            _event(a, now, "adjust", f"The AI desk raised the stop on {p['contract']} from ${p['stop']:,.2f} to ${new:,.2f}. {why}", role="pm", ticker=p["ticker"], strategy=p["strategy"], ai=True)
            p["stop"] = float(new)
            done.append(dict(act, contract=p["contract"]))
        elif kind == "skip_ticket" and (act.get("strategy"), act.get("ticker")) in tickets:
            veto[(act["strategy"], act["ticker"])] = why
            done.append(act)
        else:
            refused.append(dict(act, refused="not one of the three allowed actions on an open position or one of today's tickets"))
    a["desk"] = dict(time=stamp, model=m.get("model"), reports=m.get("reports", {}), errors=m.get("errors", {}), cost_usd=m.get("cost_usd"),
                     summary=(m.get("decision") or {}).get("summary"), week=(m.get("decision") or {}).get("week"),
                     rejected=(m.get("decision") or {}).get("rejected", []), actions=done, refused=refused)
    a.setdefault("meetings", []).insert(0, dict(time=stamp, actions=len(done), cost_usd=m.get("cost_usd"), summary=a["desk"]["summary"], failed=m.get("decision") is None))
    del a["meetings"][200:]
    return veto


def step(trades: dict | None = None, quotes=None, option_quote=None, now: datetime | None = None, meet=None) -> dict:
    """One pass of the monitor: mark, apply exits, let the AI desk meet, take new tickets, write the notes.
    Safe to call often."""
    from . import desk, live
    meet = meet or desk.meet
    quotes = quotes or live.quotes
    option_quote = option_quote or live.option_quote
    now = now or _now()
    today = pd.Timestamp(now.date())
    with _lock:
        a = load() or _new(now)
        if trades is None:
            try:
                trades = json.loads((ARTIFACT_DIR / "trades.json").read_text())
            except (OSError, ValueError):
                trades = {"strategies": []}
        ideas = {s["key"]: s for s in trades.get("strategies", [])}
        fresh = trades.get("for_date") and trades["for_date"] not in a["entered"]
        want = [c["ticker"] for s in ideas.values() for c in s.get("ideas", [])] if fresh else []
        try:
            stocks = quotes(list(dict.fromkeys([p["ticker"] for p in a["positions"]] + [x["ticker"] for x in a.get("shadow", []) if not x["done"]] + want + ["SPY"])))
        except Exception:
            stocks = {}
        spy = (stocks.get("SPY") or {}).get("price")
        if a["spy_start"] is None and spy:
            a["spy_start"] = spy

        # 1. mark every open position and apply its own exits
        for p in list(a["positions"]):
            px, src = _mark(p, stocks, option_quote, today)
            if px is None:
                continue
            p.update(last_price=px, last_source=src, last_time=now.isoformat(timespec="seconds"))
            hit = "the target was reached" if px >= p["target"] else "the stop was reached" if px <= p["stop"] else \
                "the exit date arrived" if str(today.date()) >= p["exit_by"] and not (p["exit_by"] == p["entry_date"] and src != "live price") else None
            if hit:
                sell, ssrc = _mark(p, stocks, option_quote, today, "sell")
                early = hit == "the stop was reached" and px > p.get("rule_stop", p["stop"])
                if early:
                    _shadow(a, p, "stop", sell or px, now, "the stop the AI desk raised was reached")
                _close(a, p, sell or px, ssrc if sell else src, "the stop the AI desk raised was reached" if early else hit, now)

        # 1b. keep following what the AI desk closed or skipped, to the rule's own exit
        for x in a.get("shadow", []):
            if x["done"]:
                continue
            px, src = _mark(x, stocks, option_quote, today)
            if px is None:
                continue
            x["rule_price"] = px
            if px >= x["target"] or px <= x["stop"] or str(today.date()) >= x["exit_by"]:
                x.update(done=True, rule_exit="target" if px >= x["target"] else "stop" if px <= x["stop"] else "exit date", rule_time=now.isoformat(timespec="seconds"))

        # 1c. the AI desk meets: at each new scan, and through the day while the market is open
        if desk.enabled():
            a["desk_seen"] = now.isoformat(timespec="seconds")
        veto = {}
        if desk.due(a, now, bool(fresh)):
            veto = _meeting(a, ideas, today, now, stocks, option_quote, fresh, meet)

        # 2. take today's tickets, once per scan day, into free slots
        if fresh:
            eq = _equity(a)
            for key, share in a["plan"].items():
                s = ideas.get(key)
                if not s or not s.get("passes"):
                    continue
                held = [p for p in a["positions"] if p["strategy"] == key]
                slot = eq * share / a["slots"]
                for c in s.get("ideas", []):
                    if len(held) >= a["slots"]:
                        break
                    if any(p["ticker"] == c["ticker"] for p in held):
                        continue
                    p = dict(id=a["next_id"], strategy=key, label=s["label"], ticker=c["ticker"], name=c.get("name"), instrument=c["instrument"],
                             contract=c["contract"], strike=c.get("strike"), expiry=c.get("expiry"), implied_vol=c.get("implied_vol"), per=c["per"],
                             exit_by=c["exit_by"], entry_date=str(today.date()), ticket_date=trades["for_date"], ticket_price=c["buy_at"])
                    px, src = _mark(p, stocks, option_quote, today, "buy")
                    if px is None:
                        px, src = c["buy_at"], "the ticket's estimate (no quote)"
                    if px > c["buy_at"] * 1.10 and p["instrument"] != "shares" and src != "last trade":
                        _event(a, now, "skip", f"Did not buy {c['contract']}: it is quoted at ${px:,.2f}, more than 10% above the ticket's ${c['buy_at']:,.2f}.", ticker=c["ticker"], strategy=key)
                        continue
                    qty = int(min(slot, a["cash"]) // (px * c["per"]))
                    if qty < 1:
                        _event(a, now, "skip", f"Did not buy {c['contract']}: one {c['unit']} costs ${px * c['per']:,.0f}, more than the ${min(slot, a['cash']):,.0f} available for one {s['label']} position.",
                               ticker=c["ticker"], strategy=key)
                        continue
                    fee = FEE * qty if p["instrument"] != "shares" else 0.0
                    cost = px * qty * c["per"] + fee
                    tgt, stp = px * (1 + c["target_pct"]), px * (1 - c["stop_pct"])
                    if (key, c["ticker"]) in veto:
                        why = veto[(key, c["ticker"])]
                        _shadow(a, dict(p, qty=qty, entry_price=px, cost=cost, target=tgt, stop=stp), "skip", px, now, why)
                        _event(a, now, "skip", f"The AI desk passed on {c['contract']}: {why}", role="pm", ticker=c["ticker"], strategy=key, ai=True)
                        continue
                    p.update(qty=qty, entry_price=px, entry_source=src, entry_time=now.isoformat(timespec="seconds"), cost=cost, target=tgt, stop=stp,
                             last_price=px, last_source=src, last_time=now.isoformat(timespec="seconds"))
                    a["next_id"] += 1
                    a["cash"] -= cost
                    a["positions"].append(p)
                    held.append(p)
                    _event(a, now, "buy", f"Bought {qty} {c['contract']} at ${px:,.2f} ({src}) for ${cost:,.0f}. Sell at ${tgt:,.2f}, stop at ${stp:,.2f}, out by {c['exit_by']}.",
                           ticker=c["ticker"], strategy=key)
            a["entered"].append(trades["for_date"])
            del a["entered"][:-400]

        # 3. the day's line in the record, and the monitor's notes
        eq = _equity(a)
        row = dict(date=str(today.date()), equity=eq, cash=a["cash"], spy=spy)
        if a["equity"] and a["equity"][-1]["date"] == row["date"]:
            a["equity"][-1] = row
        else:
            a["equity"].append(row)
        a["marked_at"] = now.isoformat(timespec="seconds")
        a["notes"] = notes(a, ideas, today)
        _save(a)
        return a


# ----------------------------------------------------------------------------------------------- notes
def weeks(a: dict) -> list[dict]:
    """Result by calendar week: the account against the S&P 500 fund (SPY) over the same days."""
    if not a["equity"]:
        return []
    e = pd.DataFrame(a["equity"])
    e["week"] = pd.to_datetime(e["date"]).dt.to_period("W-FRI")
    out, prev_eq, prev_spy = [], a["start_cash"], a.get("spy_start")
    closed = pd.DataFrame(a["closed"]) if a["closed"] else pd.DataFrame(columns=["exit_time", "pnl"])
    if len(closed):
        closed["week"] = pd.to_datetime(closed["exit_time"].str[:10]).dt.to_period("W-FRI")
    for w, g in e.groupby("week", sort=True):
        end, spy = float(g["equity"].iloc[-1]), g["spy"].dropna().iloc[-1] if g["spy"].notna().any() else None
        c = closed[closed["week"] == w] if len(closed) else closed
        out.append(dict(week_of=str(w.start_time.date()), through=g["date"].iloc[-1], start=prev_eq, end=end, pnl=end - prev_eq, ret=end / prev_eq - 1,
                        spy_ret=(spy / prev_spy - 1) if spy and prev_spy else None, closed=int(len(c)), realised=float(c["pnl"].sum()) if len(c) else 0.0,
                        wins=int((c["pnl"] > 0).sum()) if len(c) else 0))
        prev_eq, prev_spy = end, spy or prev_spy
    return out[::-1]


ROLES = {
    "quant": "Quant: tests every ticket rule on the record and says which ways of trading are open today.",
    "analyst": "Analyst: reads insider trades, analyst changes, big holders and news for the stocks held.",
    "trader": "Trader: buys the tickets at the quoted price and sells at the target, the stop or the exit date.",
    "risk": "Risk manager: watches each position against its stop and its exit date, and how the money is spread.",
    "pm": "Portfolio manager: splits the money between the ways of trading and reports the week.",
}


def notes(a: dict, ideas: dict, today: pd.Timestamp) -> list[dict]:
    """What each role on the desk sees right now, in plain words. Every role is a fixed set of rules; a role acts
    only where a tested rule tells it to, and otherwise reports."""
    from . import signals
    out = []
    say = lambda role, level, text, **k: out.append(dict(role=role, level=level, text=text, **k))

    # quant: which strategies are open
    for key, s in ideas.items():
        c = s.get("condition")
        if not s.get("passes"):
            say("quant", "info", f"{s['label']}: closed. {s.get('why_not') or 'The rule did not pass its test.'}")
        elif c and not c["active"]:
            say("quant", "info", f"{s['label']}: waiting. {c['text']} The past 5 sessions: {(c.get('now') or 0) * 100:+.1f}%.")
        elif c:
            say("quant", "good", f"{s['label']}: open today. The average stock moved {(c.get('now') or 0) * 100:+.1f}% over the past 5 sessions, past the {c['threshold'] * 100:.0f}% line.")

    # portfolio manager: the week against what the record says an average week is
    wk = weeks(a)
    expect = 0.0
    for p in a["positions"]:
        r = (ideas.get(p["strategy"]) or {}).get("record") or {}
        if r.get("held"):
            expect += p["cost"] * r["avg"] / r["held"] * 5
    if wk:
        w = wk[0]
        say("pm", "info", f"This week so far: {w['pnl']:+,.0f} dollars ({w['ret'] * 100:+.2f}%)."
            + (f" The S&P 500 fund over the same days: {w['spy_ret'] * 100:+.2f}%." if w.get("spy_ret") is not None else ""))
        if expect:
            say("pm", "info", f"On the tested record the positions held earn about {expect:+,.0f} dollars in an average week. Single weeks vary far more than that: "
                "most of the result comes from the minority of trades that reach their target.")
            if w["pnl"] < expect:
                say("pm", "info", "The week is behind that average. No tested rule says to add risk to catch up, so nothing is added. Losses are cut at each ticket's stop.")
    eq = _equity(a)
    for k, share in a["plan"].items():
        used = sum((p.get("last_price") or p["entry_price"]) * p["qty"] * p["per"] for p in a["positions"] if p["strategy"] == k)
        if eq and used / eq > share * 1.5:
            say("pm", "warn", f"{(ideas.get(k) or {}).get('label', k)} has grown to {used / eq * 100:.0f}% of the account against a plan of {share * 100:.0f}%. Nothing is trimmed before a ticket's own exit.")

    # risk manager: each position against its stop, target and date
    for p in a["positions"]:
        px = p.get("last_price") or p["entry_price"]
        move = px / p["entry_price"] - 1
        to_stop = (p["entry_price"] - px) / (p["entry_price"] - p["stop"]) if p["entry_price"] > p["stop"] else 0
        to_tgt = (px - p["entry_price"]) / (p["target"] - p["entry_price"]) if p["target"] > p["entry_price"] else 0
        left = int(pd.bdate_range(today, pd.Timestamp(p["exit_by"])).size) - 1
        if to_stop >= 0.6:
            say("risk", "warn", f"{p['contract']} is {move * 100:+.0f}% and {to_stop * 100:.0f}% of the way to its stop at ${p['stop']:,.2f}. It is sold automatically if it gets there.", ticker=p["ticker"])
        elif to_tgt >= 0.6:
            say("risk", "good", f"{p['contract']} is {move * 100:+.0f}% and {to_tgt * 100:.0f}% of the way to its sell price of ${p['target']:,.2f}.", ticker=p["ticker"])
        if 0 <= left <= 2 and p["exit_by"] != p["entry_date"]:
            say("risk", "warn", f"{p['contract']} reaches its exit date ({p['exit_by']}) in {left} session{'s' if left != 1 else ''}. It is sold then whatever the price.", ticker=p["ticker"])
    names = {}
    for p in a["positions"]:
        names[p["ticker"]] = names.get(p["ticker"], 0) + (p.get("last_price") or p["entry_price"]) * p["qty"] * p["per"]
    if names and eq:
        t, v = max(names.items(), key=lambda kv: kv[1])
        if v / eq > 0.25:
            say("risk", "warn", f"{t} is {v / eq * 100:.0f}% of the account across its positions. The same few companies are picked for every time frame, so one bad report hits several positions at once.", ticker=t)

    # analyst: what is on file for the stocks held
    for t in names:
        for g in signals.for_symbol(t, today.date(), top=4):
            if g["strong"] or g["tone"] == "bad":
                say("analyst", "good" if g["tone"] == "good" else "warn", f"{t}: {g['text']}", ticker=t)

    # trader: how good the prices are
    soft = [p["ticker"] for p in a["positions"] if p.get("last_source") in ("last trade", "estimate from the stock price")]
    if soft:
        say("trader", "info", f"{len(soft)} option position{'s are' if len(soft) != 1 else ' is'} marked at the last trade or an estimate because there is no two-sided quote right now (market closed or a thin contract).")
    if not a["positions"] and not a["closed"]:
        say("trader", "info", "No tickets have been taken yet. The account buys the trade desk's tickets at the next scan.")
    return out


def _desk_on(a: dict | None = None) -> bool:
    """Whether the AI desk is running. The web service does not hold the AI key (the two-minute loop does), so it
    goes by the last time a pass that had the key marked the account."""
    from . import desk
    if desk.enabled():
        return True
    seen = (a or {}).get("desk_seen")
    return bool(seen) and (_now() - datetime.fromisoformat(seen)).total_seconds() < 4 * 86400   # longer than a holiday weekend


def _score(a: dict) -> dict:
    """What the AI desk's decisions added or cost against the plain rules, decision by decision."""
    rows = [dict(kind=x["kind"], contract=x["contract"], ticker=x["ticker"], when=x["desk_time"], reason=x["desk_reason"], desk_price=x["desk_price"],
                 rule_price=x["rule_price"], settled=x["done"], rule_exit=x.get("rule_exit"), effect=_shadow_effect(x)) for x in reversed(a.get("shadow", []))]
    return dict(decisions=len(rows), settled=sum(r["settled"] for r in rows), effect=sum(r["effect"] for r in rows),
                helped=sum(r["effect"] > 0 for r in rows), spent_usd=round(sum(m.get("cost_usd") or 0 for m in a.get("meetings", [])), 2), rows=rows[:40])


def view() -> dict:
    """The account as the page shows it: totals, weeks, positions with their marks, the monitor's notes and log."""
    a = load()
    if a is None:
        return dict(started=False, start_cash=START_CASH, plan=PLAN, slots=SLOTS, roles=ROLES, desk_on=_desk_on())
    eq = _equity(a)
    spy = next((r["spy"] for r in reversed(a["equity"]) if r.get("spy")), None)
    pos = []
    for p in a["positions"]:
        px = p.get("last_price") or p["entry_price"]
        pos.append(dict(p, value=px * p["qty"] * p["per"], pnl=px * p["qty"] * p["per"] - p["cost"], ret=px * p["qty"] * p["per"] / p["cost"] - 1))
    wins = [c for c in a["closed"] if c["pnl"] > 0]
    by = {}
    for k in a["plan"]:
        o = [p for p in pos if p["strategy"] == k]
        c = [x for x in a["closed"] if x["strategy"] == k]
        by[k] = dict(open=len(o), invested=sum(p["cost"] for p in o), open_pnl=sum(p["pnl"] for p in o), closed=len(c),
                     realised=sum(x["pnl"] for x in c), wins=sum(x["pnl"] > 0 for x in c), share=a["plan"][k])
    return dict(started=True, started_at=a["started_at"], marked_at=a["marked_at"], start_cash=a["start_cash"], equity=eq, cash=a["cash"],
                pnl=eq - a["start_cash"], ret=eq / a["start_cash"] - 1, spy_ret=(spy / a["spy_start"] - 1) if spy and a.get("spy_start") else None,
                realised=sum(c["pnl"] for c in a["closed"]), open_pnl=sum(p["pnl"] for p in pos), closed_n=len(a["closed"]), wins=len(wins),
                plan=a["plan"], slots=a["slots"], by_strategy=by, positions=sorted(pos, key=lambda p: p["ret"]), closed=a["closed"][:60],
                weeks=weeks(a), curve=a["equity"][-260:], notes=a.get("notes", []), events=a["events"][:80], roles=ROLES,
                desk=a.get("desk"), desk_on=_desk_on(a), meetings=a.get("meetings", [])[:20], desk_score=_score(a))


def stale(a: dict | None = None) -> bool:
    a = a if a is not None else load()
    if not a or not a.get("marked_at"):
        return True
    return (_now() - datetime.fromisoformat(a["marked_at"])).total_seconds() > STALE_S


if __name__ == "__main__":
    s = step()
    print(f"paper account: equity ${_equity(s):,.0f}, {len(s['positions'])} open, {len(s['closed'])} closed")
    for e in s["events"][:25]:
        print(" ", e["time"], e["text"])
