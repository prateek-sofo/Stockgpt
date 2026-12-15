"""The desk's AI team: five Claude agents that read the paper account and decide whether to step in.

Four specialists (quant, analyst, trader, risk manager) each read the same briefing and write a short view with
proposals. The portfolio manager reads all four and makes the final call. The briefing holds only facts the app
already has on file: positions and their marks, each rule's tested record, dated signals, the week so far.

What the team may do is fixed in code, not left to the prompt. Every action lowers risk:
  close         sell an open position now, before its ticket's own exit
  tighten_stop  raise a position's stop (never lower it)
  skip_ticket   pass on one of today's new tickets
The team cannot buy anything that is not a ticket, add to a position, lower a stop or move a target.

None of these early decisions has a tested record, so the account keeps score: every position the team closes
or skips is still followed on paper to the exit its rule would have taken (paper.py, "shadow"), and the page
shows what the team's judgment added or cost against the plain rules.

Needs ANTHROPIC_API_KEY (or a signed-in profile). Without one the account runs on the rules alone.
Settings: STOCKGPT_DESK=off, STOCKGPT_DESK_MODEL, STOCKGPT_DESK_EFFORT, STOCKGPT_DESK_EVERY (seconds between
meetings in market hours), STOCKGPT_DESK_MAX_PER_DAY.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

MODEL = os.getenv("STOCKGPT_DESK_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("STOCKGPT_DESK_EFFORT", "medium")
EVERY_S = int(os.getenv("STOCKGPT_DESK_EVERY", "3600"))
MAX_PER_DAY = int(os.getenv("STOCKGPT_DESK_MAX_PER_DAY", "8"))
PRICE = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50), "claude-fable-5-2": (8.0, 40.0)}
SPECIALISTS = ("quant", "analyst", "trader", "risk")


class Point(BaseModel):
    text: str
    level: Literal["info", "good", "warn"]
    ticker: str | None


class Proposal(BaseModel):
    action: Literal["close", "tighten_stop", "skip_ticket"]
    position_id: int | None      # for close and tighten_stop: the id of the open position
    ticker: str
    strategy: str | None         # for skip_ticket: the strategy key of the ticket
    new_stop: float | None       # for tighten_stop: the new stop price of the contract or share
    reason: str
    confidence: Literal["low", "medium", "high"]


class Report(BaseModel):
    view: str
    points: list[Point]
    proposals: list[Proposal]


class Rejected(BaseModel):
    ticker: str
    action: str
    proposed_by: str
    why_not: str


class Decision(BaseModel):
    summary: str
    week: str
    actions: list[Proposal]
    rejected: list[Rejected]


CHARTER = """You are one member of a small trading desk that runs a paper account (no real money) for a public research app. \
The account follows "tickets": trades produced by fixed rules that were each tested on 2019 to 2026 prices. Every ticket has \
a buy price, a sell price (target), a stop and a last day to hold, and the account already applies those exits by itself.

The desk exists to answer one question at each meeting: is there a specific reason, visible in the briefing, to step in \
before a ticket's own exit? The desk can only lower risk. The three actions are:
- close: sell an open position now.
- tighten_stop: raise a position's stop. new_stop must be above the current stop and below the current price.
- skip_ticket: pass on one of today's new tickets (listed under new_tickets) before it is bought.
The desk cannot buy anything else, add to a position, lower a stop, move a target or use borrowed money.

What the record says about stepping in, so you can weigh it:
- The rules were tested as written. Early exits and skipped tickets were not tested, and the account scores every one \
of them against what the rule would have done.
- Most of each rule's profit comes from the minority of trades that reach their target. Option tickets are expected to \
lose often and by a lot (see each strategy's win rate and worst trade in ten). A position being down, on its own, is the \
normal path of these trades and is not a reason to act.
- Being behind for the week is not a reason to act either. There is no action that adds risk, so a weekly target can \
only be protected by cutting a position whose reason for being held has changed.
So the default is no action. Propose one only when you can point to a specific, dated fact in the briefing that changes \
the case for that position: for example an earnings report that falls before the exit date of a short option, heavy \
concentration in one company across several positions, a downgrade or insider selling that arrived after the ticket was \
issued, a price that cannot be trusted, or a position that has run most of the way to its target with little time left.

Use only what is in the briefing. Do not bring in prices, news or facts from memory, and do not guess at numbers that \
are not there. If the briefing does not support a view, say that it does not. Write for a reader with no finance \
background: short plain sentences, no jargon, no hype. Give money as dollars and chances as "N of 100"."""

ROLE = {
    "quant": "You are the quant. Read the strategies' tested records and today's conditions. Say which ways of trading are open, "
             "what an average week and a bad week look like for the positions held given those records, and whether any position's "
             "ticket no longer matches the rule that issued it (for example its condition has lapsed). Flag where the numbers rest "
             "on estimated option prices.",
    "analyst": "You are the research analyst. Read the dated signals for each company held or about to be bought: insider trades, "
               "large holders, analyst changes, news, upcoming earnings. Say what changed since each ticket was issued and what "
               "did not. Separate facts that bear on the holding period from background.",
    "trader": "You are the trader. Read how each position is priced (two-sided quote, last trade or estimate), how far it sits from "
              "its stop and target, and how many sessions remain. Say which marks can be trusted, which exits are close, and "
              "whether any new ticket is priced too far from its ticket to take.",
    "risk": "You are the risk manager. Read how the money is spread across companies, strategies and exit dates. Say where one "
            "event could hit several positions at once, how much the account loses if every position hits its stop, and which "
            "positions carry an event (such as earnings) before their exit date.",
}

PM = "You are the portfolio manager and you make the final call. You have the briefing and the four written views below. Decide " \
     "which proposals to carry out. Carry one out only if its reason is a specific fact from the briefing and it holds up against " \
     "the other views; when two members disagree, say whose point you found stronger and why. You may also act where no one " \
     "proposed, on the same standard. List every proposal you turn down with the reason. In 'week', report the week so far against " \
     "the average week the records imply, in plain words, without promising a result. In 'summary', give the desk's position in " \
     "two or three sentences. No actions is a normal and acceptable outcome."


def enabled() -> bool:
    if os.getenv("STOCKGPT_DESK", "").lower() in ("off", "0", "false"):
        return False
    if not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def market_open(now: datetime) -> bool:
    t = now.astimezone(ZoneInfo("America/New_York"))
    return t.weekday() < 5 and (9, 30) <= (t.hour, t.minute) < (16, 0)


def due(account: dict, now: datetime, fresh: bool) -> bool:
    """A meeting is held at each new scan, and at most every EVERY_S seconds while the market is open."""
    if not enabled():
        return False
    past = [m["time"] for m in account.get("meetings", [])]
    if sum(t[:10] == now.isoformat()[:10] for t in past) >= MAX_PER_DAY:
        return False
    if fresh:
        return True
    if not account.get("positions") or not market_open(now):
        return False
    return not past or (now - datetime.fromisoformat(past[0])).total_seconds() >= EVERY_S


def _cost(usage, model: str) -> float | None:
    p = PRICE.get(model)
    if p is None or usage is None:
        return None
    inp = (usage.input_tokens or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * 1.25 + (getattr(usage, "cache_read_input_tokens", 0) or 0) * 0.1
    return (inp * p[0] + (usage.output_tokens or 0) * p[1]) / 1e6


def _ask(client, system: str, content: str, fmt):
    """One agent's turn. Returns (parsed or None, cost in dollars or None, error text or None)."""
    import anthropic
    try:
        r = client.beta.messages.parse(
            model=MODEL, max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",   # a declined request is re-run on a fallback model
            thinking={"type": "adaptive"}, output_config={"effort": EFFORT},
            system=system, messages=[{"role": "user", "content": content}], output_format=fmt)
    except anthropic.RateLimitError:
        return None, None, "rate limited"
    except anthropic.APIStatusError as e:
        return None, None, f"API error {e.status_code}"
    except anthropic.APIConnectionError:
        return None, None, "could not reach the API"
    cost = _cost(r.usage, MODEL)
    if r.stop_reason == "refusal":
        return None, cost, "the model declined"
    if r.stop_reason == "max_tokens" or r.parsed_output is None:
        return None, cost, "no complete answer"
    return r.parsed_output, cost, None


def meet(briefing: dict, client=None) -> dict:
    """Hold one meeting on a briefing. Returns the views, the portfolio manager's decision and what it cost.
    Makes five model calls: the four specialists at once, then the portfolio manager."""
    if client is None:
        import anthropic
        client = anthropic.Anthropic(max_retries=3, timeout=180.0)
    facts = "Briefing (JSON):\n" + json.dumps(briefing, default=str, separators=(",", ":"))
    with ThreadPoolExecutor(len(SPECIALISTS)) as pool:
        got = list(pool.map(lambda k: _ask(client, CHARTER + "\n\n" + ROLE[k], facts, Report), SPECIALISTS))
    reports, errors, cost = {}, {}, 0.0
    for k, (rep, c, err) in zip(SPECIALISTS, got):
        cost += c or 0.0
        if rep is None:
            errors[k] = err
        else:
            reports[k] = rep.model_dump()
    out = dict(model=MODEL, reports=reports, errors=errors, decision=None)
    if reports:
        views = "\n\n".join(f"## {k}\n{json.dumps(v, separators=(',', ':'))}" for k, v in reports.items())
        dec, c, err = _ask(client, CHARTER + "\n\n" + PM, facts + "\n\nThe desk's views:\n" + views, Decision)
        cost += c or 0.0
        if dec is None:
            errors["pm"] = err
        else:
            out["decision"] = dec.model_dump()
    out["cost_usd"] = round(cost, 4)
    return out
