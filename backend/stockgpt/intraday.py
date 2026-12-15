"""The two-minute loop: every new piece of company news gets a timestamp, a live price, and a test.

Each cycle (default every 120 seconds):
  1. pull what is new: Sofo World's news and events when it is connected (SOFO_WORLD_URL), and the
     SEC's real-time feed of 8-K filings, which needs no key and is always on;
  2. for every item about a listed company, record an alert: when it was published, when we saw it,
     the live price at that moment, and what each simple rule would do;
  3. give it an entry, the price a trade on it could have had: the live price for news seen in regular hours,
     the next session's opening price for news seen before the open or after the close;
  4. come back to every alert 30 and 60 minutes later (regular hours only) and at the close of the session it
     entered, and write down what the stock did since the entry, against the S&P 500 over the same time.

Nothing here assumes a rule works. The rules are hypotheses, and the scorecard is the evidence:
  first_move   trade in the direction the stock has already moved today when the news is seen
  tone         trade in the direction of the news itself (good news up, bad news down)
  model        trade the side the morning scan gave this stock, if it gave one

What does not count as news (see `left_out`):
  stale        more than MAX_AGE_MIN minutes had passed since publication when the loop first saw it. A crawler
               finds old pages every day; a price taken weeks after an article says nothing about a reaction to it.
  mismatch     the headline does not name the company (see `company_named`), or has the ticker as an ordinary
               acronym ("AEO" for answer engine optimisation) with nothing that points to the company.
  repeat       another copy of a story that already raised an alert for the same company (see `story_keys`). Forty sites
               carrying one press release are one result, not forty.
New items like these raise no alert. Alerts stored before this check existed keep their records in alerts.json, and
the scorecard and the median delay leave them out.

Why the open and not a price from extended hours: most stocks with a filing trade rarely or not at all then, so the
last print is often the 16:00 close from before the news. Until Dec 15, 2026 alerts were marked from that price, which
credited the rules with the overnight gap. Those alerts keep their records too, and the rules' averages leave them out.
The same goes for results from that time saved without the S&P 500's move taken off (see `unadjusted`).

alerts.json holds the recent alerts. A finished one that leaves it goes to results.jsonl, whole, and its numbers are added
to totals.json, so the scorecard covers every alert ever raised. totals.json is rebuilt from results.jsonl when it is
missing: delete it after changing what counts.

    python -m stockgpt.intraday once        # one cycle
    python -m stockgpt.intraday loop        # every two minutes until stopped
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import time
from datetime import datetime, timezone

import httpx
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar
from pandas.tseries.offsets import CustomBusinessDay

from . import live
from .config import ARTIFACT_DIR, DATA_DIR
from .sources.filings import UA, label

DIR = ARTIFACT_DIR / "intraday"
FEED = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&count=100&output=atom"
HORIZONS = (("m30", 30), ("m60", 60))
ET = "America/New_York"
COST_BP = 10.0                                         # round trip, for a trade made minutes after news
MAX_AGE_MIN = 60                                       # older than this at first sight is not news; also the longest timed mark
SOFO_WINDOW = pd.Timedelta(hours=2)                    # re-read every cycle; longer than MAX_AGE_MIN, so no fresh article falls out of it
SEEN_KEPT = 20000                                      # has to stay well above what one read of SOFO_WINDOW can return (5,000)
ALERTS_KEPT = 3000                                     # in alerts.json, besides those waiting for a mark or young enough to have copies
STORY_DAYS = 3                                         # a copy of a story seen this long after its first alert is still a copy
CLOCK_SKEW_MIN = 5                                     # dated further ahead than this, the publication time cannot be trusted
SEC_DAY = CustomBusinessDay(calendar=USFederalHolidayCalendar())
# Companies the press calls by their ticker although the listed name does not contain it
KNOWN_BY_TICKER = {"ADM", "ADP", "AIG", "AMD", "BMO", "GE", "GM", "HPE", "IBM", "JPM", "TSM", "UPS", "WBD"}
# Brands the press uses that share no word with the listed name
BRANDS = {"SPCX": {"spacex"}, "GOOG": {"google", "youtube"}, "GOOGL": {"google", "youtube"}, "META": {"facebook", "instagram", "whatsapp"},
          "T": {"at and t"}, "TEAM": {"jira"}}
# Company names that alone in a headline are as often a person, a place, a product or a plain word (Governor Abbott,
# Josh Jacobs, an RTX 5090, Pearson Airport): they need a longer form of the name or a stock reference beside them
AMBIGUOUS_NAMES = set("""abbott angi ball bandwidth bill block carrier cato crypto donaldson gap inter jacobs kbr lennox match monro
    nasdaq otis pearson rekor rtx snap solana target trimble tyson unity wabash workhorse worthington""".split()) | {"state street"}
# Words in company names that also turn up in headlines about anything else
COMMON_NAME_WORDS = set("""a ab ag american and at bancorp bank brands capital class co common company corp corporation de
    energy enterprise enterprises entertainment financial first foods general global group health holding holdings inc
    industries institute international limited llc lp ltd media national new nv of partners plc products resources sa service
    services solutions stock systems technical technologies technology the trust united universal""".split())


def _now() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(timezone.utc))


def _state() -> dict:
    p = DIR / "state.json"
    return json.loads(p.read_text()) if p.exists() else {"seen": [], "started": _now().isoformat()}


def _alerts() -> list[dict]:
    p = DIR / "alerts.json"
    return json.loads(p.read_text()) if p.exists() else []


def _save(alerts: list[dict], state: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    state["seen"] = state["seen"][-SEEN_KEPT:]
    # an alert waits up to five days for its last mark, and is what later copies of its story are compared with
    old, gone = [], []
    for a in alerts[:-ALERTS_KEPT]:
        (gone if a.get("done") and _now() - pd.Timestamp(a["seen_at"]) >= pd.Timedelta(days=STORY_DAYS) else old).append(a)
    if gone:
        _archive(gone)                                 # before alerts.json is written: a crash in between loses nothing
    _write(DIR / "alerts.json", json.dumps(old + alerts[-ALERTS_KEPT:], separators=(",", ":")))
    _write(DIR / "state.json", json.dumps(state))


def _write(path, text: str) -> None:
    """Replace a file in one step, so that a stop halfway never leaves half a file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def _archive(gone: list[dict]) -> None:
    """Append finished alerts to results.jsonl, once each: after a crash before alerts.json was written they come again,
    and are then among the last lines of the file."""
    p = DIR / "results.jsonl"
    last = set()
    if p.exists():
        with p.open("rb") as f:
            f.seek(max(0, p.stat().st_size - 20_000_000))
            lines = f.read().split(b"\n")
        for line in lines:
            try:
                last.add(json.loads(line)["id"])
            except (ValueError, KeyError):             # the first line may be cut, and the last after a crash
                continue
    new = [json.dumps(a, separators=(",", ":")) + "\n" for a in gone if a["id"] not in last]
    with p.open("a") as f:
        if p.stat().st_size and lines[-1]:             # a line cut short by a crash must not swallow the next one
            f.write("\n")
        f.writelines(new)


def _archived() -> dict:
    """The tally of results.jsonl. totals.json remembers how far it has counted, so a cycle reads only what is new."""
    p, t = DIR / "results.jsonl", DIR / "totals.json"
    if not p.exists():
        return _tally([])
    tot = json.loads(t.read_text()) if t.exists() else {"bytes": 0, "tally": _tally([])}
    size = p.stat().st_size
    if tot["bytes"] > size:                            # another file than the one counted
        tot = {"bytes": 0, "tally": _tally([])}
    if tot["bytes"] < size:
        rows = []
        with p.open("rb") as f:
            f.seek(tot["bytes"])
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
            tot = {"bytes": f.tell(), "tally": _add(tot["tally"], _tally(rows))}
        _write(t, json.dumps(tot))
    return tot["tally"]


def public_at(source: str, published_at: str) -> pd.Timestamp:
    """When an item could first be read. The SEC accepts filings until 22:00 New York time but holds those
    accepted after 17:30 until 06:00 on its next working day, so that is when their clock starts."""
    t = pd.Timestamp(published_at)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    if source != "SEC filing":
        return t
    ny = t.tz_convert(ET)
    if (ny.hour, ny.minute) < (17, 30) and SEC_DAY.is_on_offset(ny.tz_localize(None).normalize()):
        return t
    day = (ny.tz_localize(None).normalize() + SEC_DAY).normalize()
    return (day + pd.Timedelta(hours=6)).tz_localize(ET).tz_convert("UTC")


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", html.unescape(text or "").lower())


def acronym_mismatch(ticker: str, name: str, headline: str, body: str | None = None) -> bool:
    """True when the headline uses the ticker's letters as a word and nothing ties them to the company: no stock
    reference ($AEO, NYSE: AEO, AEO stock), and no word of its name in the headline or the opening text. Deliberately
    narrow: a headline without the ticker in it is never judged here."""
    head, t = html.unescape(headline or ""), re.escape(ticker)
    if ticker in KNOWN_BY_TICKER or not re.search(rf"(?<![A-Za-z0-9]){t}(?![A-Za-z0-9])", head):
        return False
    text = head + " " + html.unescape(body if isinstance(body, str) else "")
    if re.search(rf"\$\s?{t}\b|\b(?:NYSE|NASDAQ|Nasdaq|CBOE|OTC\w*)(?:\s?(?:American|Arca|GS|GM|CM))?\s?:\s?{t}\b"
                 rf"|\b{t}\s+(?:[Ss]tock|[Ss]hares|STOCK|SHARES)\b", text):
        return False
    full = [w for w in _words(name.split("/")[0]) if w not in ("inc", "corp", "corporation", "co", "company", "ltd", "plc", "the")]
    own = {w for w in full if w not in COMMON_NAME_WORDS and len(w) > 1}
    if ticker.lower() in own or own & set(_words(text)):
        return False
    return not (full and f" {' '.join(full)} " in f" {' '.join(_words(text))} ")


def _stock_reference(ticker: str, text: str) -> bool:
    t = re.escape(ticker)
    return bool(re.search(rf"\$\s?{t}\b|\b(?:NYSE|NASDAQ|Nasdaq|CBOE|OTC\w*)(?:\s?(?:American|Arca|GS|GM|CM))?\s?:\s?{t}\b"
                          rf"|\b{t}\s+(?:[Ss]tock|[Ss]hares|STOCK|SHARES)\b|\({t}\)", text))


def company_named(it: dict, name: str) -> bool:
    """Whether the headline of a Sofo World article names the company it was matched to. Sofo World matches any name or
    alias it holds, also in the opening text: "utilities" to Honeywell, "offline" to American Eagle, the "tempus" of
    filler text to Tempus AI, a photo credit to Getty Images. Here the matched words have to be in the headline, written
    as a name, and belong to the listed name or a known brand. An article from the company's own site needs no name."""
    head = html.unescape(it["headline"] or "")
    if _stock_reference(it["ticker"], head) or (it.get("subject") and str(it.get("method")).startswith("subject_hint")):
        return True
    full = [w for w in _words(name.split("/")[0].replace("&", " and "))]
    own = {w for w in full if w not in COMMON_NAME_WORDS and len(w) > 1}
    brands = BRANDS.get(it["ticker"], set())
    toks = re.findall(r"[^\W_]+", head.replace("&", " and "))
    low = [w.lower() for w in toks]                    # accents kept: Cádiz is not Cadiz, über is not Uber

    def in_headline(phrase: str) -> bool:
        p = phrase.split()
        return any(low[i: i + len(p)] == p and any(w != w.lower() for w in toks[i: i + len(p)]) for i in range(len(low) - len(p) + 1))

    tagged = it.get("method") == "ticker"              # the publisher's own stock tag on the article
    if it.get("mention") and not tagged:
        said = {" ".join(_words(it["mention"]))}
        initials = "".join(w[0] for w in full if w not in ("inc", "corp", "corporation", "co", "company", "ltd", "plc", "the"))
        said = {m for m in said if m in brands or own & set(m.split()) or m == initials}
    else:                                              # no matched words to go by: any distinctive word of the name
        said = own | brands
    said = {m for m in said if in_headline(m)}
    if said - AMBIGUOUS_NAMES or (said and tagged):
        return True
    return bool(said) and any(in_headline(" ".join(full[i: i + 2])) for i in range(len(full) - 1) if said & set(full[i: i + 2]))


def story_keys(a: dict) -> set[tuple]:
    """What marks an article, or the alert it raised, as a copy of another about the same company: Sofo World's story
    group, or the same headline. Filings have none: their headlines are our own labels, shared by unrelated filings."""
    if a["source"] == "SEC filing":
        return set()
    keys = {(a["ticker"], "headline", " ".join(_words(a["headline"])))}
    return keys | {(a["ticker"], "story", a["story"])} if a.get("story") else keys


def why_not_news(it: dict, name: str, seen_at: pd.Timestamp) -> str | None:
    """"stale" or "mismatch" when an item must not raise an alert, else None."""
    age = (seen_at - public_at(it["source"], it["published_at"])).total_seconds() / 60
    if not age <= MAX_AGE_MIN:                         # also when there is no publication time
        return "stale"
    if it["source"] == "SEC filing":                   # matched by the SEC's own company number, dated by the SEC
        return None
    if age < -CLOCK_SKEW_MIN:                          # dated in the future: its real age is unknown
        return "stale"
    if "mention" in it and not company_named(it, name):  # new articles only: stored alerts do not say what was matched
        return "mismatch"
    return "mismatch" if acronym_mismatch(it["ticker"], name, it["headline"], it.get("body")) else None


def left_out(a: dict) -> str | None:
    """Why a stored alert is not counted, or None. Judged when read, so the stored record never changes; alerts
    raised since the check exists passed it at first sight, with the article's opening text, and are not judged again."""
    return None if a.get("checked") else why_not_news(a, a.get("name", ""), pd.Timestamp(a["seen_at"]))


def _quotes(tickers) -> dict[str, dict]:
    """Quotes for any number of tickers, always with SPY: live.quotes answers PER_CALL symbols and drops the rest."""
    syms = ["SPY"] + sorted(set(tickers) - {"SPY"})
    out = {}
    for i in range(0, len(syms), live.PER_CALL):
        out.update(live.quotes(syms[i: i + live.PER_CALL]))
    return out


def _session(x: dict | None) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """Open and close of the session a quote belongs to, once the stock has traded in it, else None (before the
    open, on a market holiday, or with no trade yet: the quoted price is then from an earlier session)."""
    if not x or x.get("state") not in ("open", "closed") or not (x.get("time") and x.get("opens_at") and x.get("closes_at")):
        return None
    opens = pd.Timestamp(x["opens_at"])
    return (opens, pd.Timestamp(x["closes_at"])) if pd.Timestamp(x["time"]) >= opens else None


def _live_entry(x: dict, spy: dict, seen_at: pd.Timestamp) -> dict | None:
    """The entry of an alert seen in regular hours. None means it waits for the next open."""
    s = _session(x)
    if not s or x["state"] != "open" or seen_at >= s[1] or not spy.get("price"):
        return None
    return dict(kind="live", time=seen_at.isoformat(), price=x["price"], spy=spy["price"])


def _open_entry(x: dict | None, spy: dict, seen_at: pd.Timestamp) -> dict | None:
    """The opening price of the session in the quotes, if that session opened after the alert was seen."""
    s = _session(x)
    if not s or s[0] <= seen_at or not _session(spy) or not x.get("open") or not spy.get("open"):
        return None
    return dict(kind="open", time=s[0].isoformat(), price=x["open"], spy=spy["open"])


def entry(a: dict) -> dict | None:
    """Where a trade on this alert could have started, or None. Alerts stored before entries were recorded have one
    only if they were seen in regular hours: otherwise their price may be from before the news."""
    if a.get("entry") or a["state"] != "open" or "entry" in a:
        return a.get("entry")
    return dict(kind="live", time=a["seen_at"], price=a["price"], spy=a.get("spy"))


def no_entry(a: dict) -> bool:
    """Marked from a price nobody could have traded at after the news. One still waiting for the open has no marks."""
    return bool(a["marks"]) and entry(a) is None


def unadjusted(a: dict, k: str) -> bool:
    """True for a result saved without the market's move taken off. Until entries were recorded, a missing S&P 500
    price counted as a move of zero, so the result equals the stock's own move."""
    return "entry" not in a and abs(a["marks"][k]["rel"] - a["marks"][k].get("ret", float("nan"))) < 1e-12


def why_not_counted(a: dict) -> str | None:
    """Why none of a stored alert's results are in the rules' averages, or None."""
    return left_out(a) or ("no_entry" if no_entry(a) else "no_market" if a["marks"] and all(unadjusted(a, k) for k in a["marks"]) else None)


def edgar_items() -> list[dict]:
    """The newest 8-K filings, as EDGAR publishes them: one request."""
    r = httpx.get(FEED, headers=UA, timeout=30)
    if r.status_code != 200:
        return []
    out = []
    for e in re.findall(r"<entry>(.*?)</entry>", r.text, flags=re.S):
        acc = re.search(r"accession-number=([\d-]+)", e)
        cik = re.search(r"\((\d{10})\)", e)
        when = re.search(r"<updated>([^<]+)</updated>", e)
        form = re.search(r'term="([^"]+)"', e)
        if not (acc and cik and when and form):
            continue
        items = ",".join(re.findall(r"Item (\d\.\d\d)", html.unescape(e)))
        link = re.search(r'href="([^"]+)"', e)
        out.append(dict(id="sec:" + acc.group(1), cik=int(cik.group(1)), published_at=pd.Timestamp(when.group(1)).tz_convert("UTC").isoformat(),
                        form=form.group(1), items=items, url=link.group(1) if link else "", source="SEC filing"))
    return out


def sofo_db_items(state: dict) -> list[dict]:
    """Beside the Sofo World database (the AWS box or the hub): every article it found in the last two hours, each cycle.
    An article shows up only once Sofo World has matched it to a company, and articles are not matched in the order
    they were found, so a cursor on first_seen skips the late ones. poll() drops what it has already judged."""
    from .sources import sofo_world
    # the table's published_at is moved up to six hours later for backtests (when Sofo World had the article);
    # the age of an article needs the publisher's own time
    state.pop("sofo_after", None)                      # the cursor used until Dec 15, 2026
    rows = sofo_world.latest(os.environ["SOFO_DATABASE_URL"], (_now() - SOFO_WINDOW).isoformat())
    return [dict(id=f"sofo:{r.url}:{r.ticker}", ticker=r.ticker, published_at=pd.Timestamp(r.original_published_at).isoformat(),
                 headline=r.headline, body=r.body, url=r.url, source=r.source or "Sofo World",
                 mention=r.mention, method=r.method, subject=bool(r.is_subject),
                 story=str(c) if pd.notna(c := getattr(r, "cluster_id", None)) else None, first_seen=pd.Timestamp(r.first_seen).isoformat()) for r in rows.itertuples()]


def sofo_items(state: dict | None = None) -> list[dict]:
    """Articles Sofo World has seen since our last pull (only when it is connected)."""
    if os.environ.get("SOFO_DATABASE_URL") and state is not None:
        try:
            return sofo_db_items(state)
        except Exception as ex:                        # the SEC feed still runs if the database is away
            print(f"sofo world read failed: {ex}", flush=True)
            return []
    if not os.environ.get("SOFO_WORLD_URL"):
        return []
    from .sources import sofo_api
    try:
        with sofo_api.client() as c:
            added = sofo_api.sync(c, "news")
    except SystemExit:
        return []
    if not added:
        return []
    rows = sofo_api.load("news").tail(added)
    out = []
    for r in rows.itertuples():
        for m in (r.mentions or []):
            if m.get("ticker") and (m.get("is_subject") or (m.get("salience") or 0) >= 0.5):
                out.append(dict(id=f"sofo:{r.article_id}:{m['ticker']}", ticker=m["ticker"], published_at=r.published_at, headline=r.title, body=getattr(r, "snippet", None),
                                url=r.url, source=r.publisher or "Sofo World", first_seen=r.first_seen,
                                mention=m.get("mention"), method=m.get("method"), subject=bool(m.get("is_subject"))))
    return out


def poll(brief: dict | None = None) -> int:
    """One pull: turn new items into alerts with a live price. Returns the number of new alerts."""
    state, alerts = _state(), _alerts()
    seen = set(state["seen"])
    listed = pd.read_parquet(DATA_DIR / "listed.parquet")
    by_cik = listed.drop_duplicates("cik").set_index("cik")
    names = dict(zip(listed["ticker"], listed["name"]))
    ideas = {i["ticker"]: i["action"] for i in (brief or {}).get("longs", []) + (brief or {}).get("shorts", [])}
    first_run = not state["seen"]
    fresh, skipped = [], state.setdefault("skipped", {"stale": 0, "mismatch": 0})
    recent = _now() - pd.Timedelta(days=STORY_DAYS)
    told = set().union(*(story_keys(a) for a in alerts if a.get("checked") and pd.Timestamp(a["seen_at"]) > recent))
    for it in edgar_items() + sofo_items(state):
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        state["seen"].append(it["id"])
        if first_run:
            continue                                   # the backlog at start-up is not news we saw arrive
        if "ticker" not in it:
            if it["cik"] not in by_cik.index:
                continue
            it["ticker"] = by_cik.at[it["cik"], "ticker"]
            lab = label(it["form"], it["items"])
            if lab is None or lab["importance"] < 2:
                continue
            it.update(headline=lab["title"], tone=lab["tone"], why=lab["why"])
        else:
            from .nlp.sentiment import LexiconScorer
            s = float(LexiconScorer().score([it["headline"]])["sentiment"].iloc[0])
            it["tone"] = "good" if s > 0.15 else "bad" if s < -0.15 else "info"
        why_not = why_not_news(it, names.get(it["ticker"], ""), _now())
        if not why_not and story_keys(it) & told:
            why_not = "repeat"
        if why_not:
            skipped[why_not] = skipped.get(why_not, 0) + 1
            continue
        told |= story_keys(it)
        fresh.append(it)
    if fresh:
        now = _now()                                   # before the quotes, so that no entry is older than its alert
        q = _quotes(f["ticker"] for f in fresh)
        spy = q.get("SPY", {})
        for it in fresh:
            x = q.get(it["ticker"])
            if not x or x.get("price") is None:
                continue
            move = x.get("chg_day")
            rules = {}
            if move is not None and abs(move) >= 0.003:
                rules["first_move"] = 1 if move > 0 else -1
            if it.get("tone") in ("good", "bad"):
                rules["tone"] = 1 if it["tone"] == "good" else -1
            if it["ticker"] in ideas:
                rules["model"] = 1 if ideas[it["ticker"]] == "BUY" else -1
            alerts.append(dict(id=it["id"], ticker=it["ticker"], name=names.get(it["ticker"], ""), headline=it["headline"], why=it.get("why", ""),
                               tone=it.get("tone", "info"), source=it["source"], url=it.get("url", ""), published_at=it["published_at"],
                               seen_at=now.isoformat(), lag_s=int((now - pd.Timestamp(it["published_at"])).total_seconds()),
                               state=x["state"], price=x["price"], chg_day=move, chg_open=x.get("chg_open"), spy=spy.get("price"),
                               rules=rules, marks={}, checked=True, story=it.get("story"), entry=_live_entry(x, spy, now)))
    _save(alerts, state)
    return len(fresh)


def mark() -> int:
    """Give waiting alerts their entry once a session has opened, and fill in what each alert's stock did since its
    entry: after 30 and 60 minutes (only for alerts seen in regular hours) and at the close. SPY's quote says which
    session it is, so stocks are only asked for when there is something to write down. Returns the number of marks."""
    state, alerts = _state(), _alerts()
    now = _now()
    spy = _quotes([]).get("SPY", {})
    day = _session(spy)                                # None before the open and on holidays
    due = []
    for a in alerts:
        age = (now - pd.Timestamp(a["seen_at"])).total_seconds() / 60
        if a.get("done") or age > 60 * 24 * 5:              # Friday evening to the close after a long weekend is 4 days
            a["done"] = True
            continue
        e = entry(a)
        if e is None:
            want = ["entry"] if day and day[0] > pd.Timestamp(a["seen_at"]) and not a["marks"] else []
        else:
            want = [k for k, m in HORIZONS if k not in a["marks"] and e["kind"] == "live" and m <= age < m + 20]
            if "close" not in a["marks"] and day and spy["state"] == "closed" and day[1] > pd.Timestamp(e["time"]):
                want.append("close")
        if want:
            due.append((a, want))
    if not due:
        _save(alerts, state)
        return 0
    q = _quotes(a["ticker"] for a, _ in due)
    spy = q.get("SPY", {})
    n = 0
    for a, want in due:
        x = q.get(a["ticker"])
        if want == ["entry"]:
            e = _open_entry(x, spy, pd.Timestamp(a["seen_at"]))
            if e:
                a["entry"] = e
            continue
        e = entry(a)
        if not x or x.get("price") is None or not e["price"] or not e["spy"] or not spy.get("price"):
            continue                                   # without the market's move there is nothing to compare with
        ret = x["price"] / e["price"] - 1
        mkt = spy["price"] / e["spy"] - 1
        for k in want:
            if k == "close":
                # the close mark needs a finished session, with a trade in it since the entry
                closed_after = x["state"] == "closed" and _session(x) and pd.Timestamp(x["time"]) >= pd.Timestamp(e["time"])
                if not closed_after:
                    continue
                a["done"] = True
            a["marks"][k] = dict(time=now.isoformat(), price=x["price"], ret=ret, rel=ret - mkt)
            n += 1
    _save(alerts, state)
    return n


def _tally(alerts: list[dict]) -> dict:
    """The sums the scorecard is made of. Two tallies add up (see `_add`), so finished alerts need not be read again."""
    out = dict(rules={}, lags={}, alerts=0, since=None, stale=0, mismatch=0, no_entry=0, no_market=0)
    for a in alerts:
        if why := left_out(a):
            out[why] += 1
            continue
        out["alerts"] += 1
        out["since"] = min(out["since"] or a["seen_at"], a["seen_at"])
        if a.get("lag_s") is not None:
            out["lags"][str(a["lag_s"])] = out["lags"].get(str(a["lag_s"]), 0) + 1
        out["no_entry"] += no_entry(a)
        if not entry(a):
            continue
        out["no_market"] += any(unadjusted(a, k) for k in a["marks"])
        for rule, side in a["rules"].items():
            for k, m in a["marks"].items():
                if not unadjusted(a, k):
                    x = side * m["rel"]
                    n, total, squares, wins = out["rules"].get(f"{rule} {k}", (0, 0.0, 0.0, 0))
                    out["rules"][f"{rule} {k}"] = [n + 1, total + x, squares + x * x, wins + (x > 0)]
    return out


def _add(a: dict, b: dict) -> dict:
    out = {k: a[k] + b[k] for k in ("alerts", "stale", "mismatch", "no_entry", "no_market")}
    out["since"] = min((x["since"] for x in (a, b) if x["since"]), default=None)
    out["lags"] = {k: a["lags"].get(k, 0) + b["lags"].get(k, 0) for k in a["lags"] | b["lags"]}
    zero = [0, 0.0, 0.0, 0]
    out["rules"] = {k: [x + y for x, y in zip(a["rules"].get(k, zero), b["rules"].get(k, zero))] for k in a["rules"] | b["rules"]}
    return out


def _median(counts: dict[str, int]) -> float | None:
    total, below, mid = sum(counts.values()), 0, []
    for lag in sorted(counts, key=int):
        before, below = below, below + counts[lag]
        mid += [int(lag)] * sum(before <= i < below for i in {(total - 1) // 2, total // 2})
    return sum(mid) / len(mid) if mid else None


def scorecard(alerts: list[dict] | None = None) -> dict:
    """Each rule's average over the alerts that were news when seen: every alert ever raised, or the ones given.
    `left_out` counts the stored ones that were not; `no_entry` the ones that were, but are marked from a price older
    than the news; `no_market` the ones with a result that was never compared with the market. Those count as alerts,
    not as results."""
    t = _tally(alerts) if alerts is not None else _add(_archived(), _tally(_alerts()))
    rows = []
    for rule in ("first_move", "tone", "model"):
        for k in ("m30", "m60", "close"):
            if f"{rule} {k}" not in t["rules"]:
                continue
            n, total, squares, wins = t["rules"][f"{rule} {k}"]
            mean = total / n
            sd = (max(squares - n * mean * mean, 0.0) / (n - 1)) ** 0.5 if n > 2 else 0.0
            rows.append(dict(rule=rule, horizon=k, n=n, mean_bp=mean * 1e4, net_bp=mean * 1e4 - COST_BP, win=wins / n,
                             t=mean / sd * n ** 0.5 if sd > 1e-9 else None))
    return dict(rows=rows, alerts=t["alerts"], median_lag_s=_median(t["lags"]), since=t["since"],
                left_out=dict(stale=t["stale"], mismatch=t["mismatch"]), no_entry=t["no_entry"], no_market=t["no_market"])


def publish() -> dict:
    alerts, state = _alerts(), _state()
    out = dict(generated_at=_now().isoformat(), started=state.get("started"), connected=dict(sofo=bool(os.environ.get("SOFO_WORLD_URL")), sec=True),
               interval_s=int(os.environ.get("STOCKGPT_INTRADAY_SECONDS", "120")), scorecard=scorecard(), max_age_min=MAX_AGE_MIN,
               skipped={"stale": 0, "mismatch": 0, "repeat": 0, **state.get("skipped", {})},
               alerts=[{**a, "entry": entry(a), "left_out": why_not_counted(a)} for a in alerts[-200:][::-1]],
               study=json.loads((ARTIFACT_DIR / "event_study.json").read_text()) if (ARTIFACT_DIR / "event_study.json").exists() else None)
    (ARTIFACT_DIR / "intraday.json").write_text(json.dumps(out, separators=(",", ":"), default=str))
    return out


def cycle() -> tuple[int, int]:
    brief = json.loads((ARTIFACT_DIR / "brief.json").read_text()) if (ARTIFACT_DIR / "brief.json").exists() else {}
    new, marked = poll(brief), mark()
    publish()
    return new, marked


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["once", "loop"])
    a = ap.parse_args()
    every = int(os.environ.get("STOCKGPT_INTRADAY_SECONDS", "120"))
    while True:
        try:
            new, marked = cycle()
            print(f"{_now():%H:%M:%S} UTC  new alerts {new}  marks {marked}", flush=True)
        except Exception as ex:                         # one bad cycle must not stop the loop
            print(f"{_now():%H:%M:%S} UTC  cycle failed: {ex}", flush=True)
        if a.cmd == "once":
            break
        time.sleep(every)
