"""The live news loop: what raises an alert, and which stored alerts the scorecard counts."""
import json

import pandas as pd
import pytest

from stockgpt import intraday

NOW = pd.Timestamp("2026-12-15T16:00:00Z")           # Tuesday, 11:00 in New York


def article(i, ticker, headline, age_min, body=None):
    return dict(id=f"sofo:{i}", ticker=ticker, headline=headline, body=body, url=f"https://n/{i}", source="Wire",
                published_at=(NOW - pd.Timedelta(minutes=age_min)).isoformat())


def filing(i, published_at):
    return dict(id=f"sec:{i}", cik=1, form="8-K", items="2.02,9.01", url="", source="SEC filing", published_at=published_at)


def stored(i, source, published_at, seen_at, ret, ticker="HON", headline="Honeywell wins an order", state="open", **more):
    lag = int((pd.Timestamp(seen_at) - pd.Timestamp(published_at)).total_seconds())
    return dict(id=i, ticker=ticker, name="HONEYWELL INTERNATIONAL INC", headline=headline, source=source, published_at=published_at,
                seen_at=seen_at, lag_s=lag, state=state, price=100.0, spy=500.0, rules=dict(first_move=1), marks=dict(close=dict(rel=ret)), **more)


@pytest.fixture
def loop(tmp_path, monkeypatch):
    """poll() on given items, with no network: returns the alerts it stored and its state."""
    pd.DataFrame([dict(ticker="HON", name="HONEYWELL INTERNATIONAL INC", cik=1, exchange="Nasdaq"),
                  dict(ticker="AEO", name="AMERICAN EAGLE OUTFITTERS INC", cik=2, exchange="NYSE")]).to_parquet(tmp_path / "listed.parquet")
    monkeypatch.setattr(intraday, "DATA_DIR", tmp_path)
    monkeypatch.setattr(intraday, "DIR", tmp_path / "intraday")
    monkeypatch.setattr(intraday, "_now", lambda: NOW)
    monkeypatch.setattr(intraday.live, "quotes", lambda ts: {t: dict(price=100.0, chg_day=0.01, chg_open=0.0, open=100.0, state="open", time=NOW.isoformat(),
                                                                       opens_at="2026-12-15T14:30:00Z", closes_at="2026-12-15T21:00:00Z") for t in ts})

    def run(articles=(), filings=(), alerts=()):
        intraday._save(list(alerts), dict(seen=["earlier"], started=NOW.isoformat()))
        monkeypatch.setattr(intraday, "sofo_items", lambda state=None: [dict(a) for a in articles])
        monkeypatch.setattr(intraday, "edgar_items", lambda: [dict(f) for f in filings])
        intraday.poll({})
        return intraday._alerts(), intraday._state()
    return run


def test_old_article_raises_no_alert(loop):
    limit = intraday.MAX_AGE_MIN
    alerts, state = loop([article("new", "HON", "Honeywell wins an order", limit - 1),
                          article("old", "HON", "Honeywell opens a plant", limit + 1),
                          article("june", "HON", "Honeywell names a chief", 4390 * 60),
                          article("future", "HON", "Honeywell to speak", -600),
                          {**article("undated", "HON", "Honeywell", 0), "published_at": None}])
    assert [a["id"] for a in alerts] == ["sofo:new"]
    assert state["skipped"] == {"stale": 4, "mismatch": 0}
    assert {"sofo:old", "sofo:june"} <= set(state["seen"])           # judged once, at first sight


def test_article_age_uses_the_publishers_time(monkeypatch):
    """sofo_world moves published_at up to six hours later for backtests; that must not make an old article look new."""
    from stockgpt.sources import sofo_world
    row = dict(url="u", ticker="HON", headline="h", body="b", source="Wire", first_seen=NOW,
               original_published_at=NOW - pd.Timedelta(hours=5), published_at=NOW, mention="honeywell", method="gazetteer", is_subject=False)
    monkeypatch.setenv("SOFO_DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(sofo_world, "latest", lambda dsn, after: pd.DataFrame([row]))
    it, = intraday.sofo_db_items({})
    assert pd.Timestamp(it["published_at"]) == NOW - pd.Timedelta(hours=5)
    assert intraday.why_not_news(it, "HONEYWELL INTERNATIONAL INC", NOW) == "stale"


def test_article_matched_after_a_newer_one_still_raises_one_alert(loop, monkeypatch):
    """Sofo World matches articles to companies out of order: one that shows up behind a newer article is not lost,
    and reading the same two hours again raises nothing twice."""
    from stockgpt.sources import sofo_world
    real = intraday.sofo_db_items
    table, asked = [], []

    def article(n, found_min_ago):
        found = NOW - pd.Timedelta(minutes=found_min_ago)
        table.append(dict(url=f"https://n/{n}", ticker="AEO", original_published_at=found - pd.Timedelta(minutes=5), published_at=found,
                          first_seen=found, headline=f"American Eagle raises its outlook, {n}", body=None, source="Wire",
                          mention="american eagle", method="gazetteer", is_subject=False))

    def latest(dsn, after):
        asked.append(pd.Timestamp(after))
        cols = ["url", "ticker", "original_published_at", "published_at", "first_seen", "headline", "body", "source", "mention", "method", "is_subject"]
        return pd.DataFrame([r for r in table if r["first_seen"] > asked[-1]], columns=cols)

    monkeypatch.setenv("SOFO_DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sofo_world, "latest", latest)
    loop([])                                                         # sets up the folder and an earlier state
    monkeypatch.setattr(intraday, "sofo_items", real)
    article("newer", 2)
    intraday.poll()
    article("matched-late", 20)
    intraday.poll()
    intraday.poll()
    assert [a["url"] for a in intraday._alerts()] == ["https://n/newer", "https://n/matched-late"]
    assert all(NOW - a == pd.Timedelta(hours=2) for a in asked) and "sofo_after" not in intraday._state()


@pytest.mark.parametrize("ticker, name, mention, method, headline, named", [
    # matched by Sofo World on words that are not the company (stored alerts, Dec 2026)
    ("HON", "HONEYWELL INTERNATIONAL INC", "utilities", "gazetteer", "Efficient Methods for Laying Utilities in Large Developments", False),
    ("AEO", "AMERICAN EAGLE OUTFITTERS INC", "offline", "gazetteer", "ESIC Recruitment 2025 - Apply Offline for 07 Posts", False),
    ("TEM", "Tempus AI, Inc.", "tempus", "gazetteer", "Basic Image Gallery Post", False),
    ("GETY", "Getty Images Holdings, Inc.", "getty images", "gazetteer", "Ella Langley Reveals Massive 2027 Tour", False),
    ("UBER", "Uber Technologies, Inc", "uber", "gazetteer", "Euskirchen: Stadtrat soll Über Poller-Konzept entscheiden", False),
    ("CDZIP", "CADIZ INC", "cadiz", "gazetteer", "Cádiz prepara su nueva estrategia turística para 2027", False),
    ("INTC", "INTEL CORP", "intel", "gazetteer", "Former intel official warns of plot", False),
    ("ABT", "ABBOTT LABORATORIES", "abbott", "gazetteer", "Texas Gov. Greg Abbott Signs Law Banning Cellphones", False),
    ("CRCW", "Crypto Co", "crypto", "gazetteer", "Trump-linked Crypto Venture Files Plans", False),
    ("ENBMF", "", "enbridge", "gazetteer", "Enbridge referred to Wisconsin DOJ", False),             # not a listed stock we know
    # the company
    ("HON", "HONEYWELL INTERNATIONAL INC", "honeywell technologies", "gazetteer", "Honeywell Technologies adds AI tools", True),
    ("ABT", "ABBOTT LABORATORIES", "abbott", "gazetteer", "Abbott Laboratories raises its dividend", True),
    ("ABT", "ABBOTT LABORATORIES", "abbott", "gazetteer", "Abbott (NYSE: ABT) raises its dividend", True),
    ("CARR", "CARRIER GLOBAL Corp", "CARR", "ticker", "Carrier sees data center sales topping $3B in 2027", True),
    ("MU", "MICRON TECHNOLOGY INC", "MU", "ticker", "Sandisk: A $94 Billion AI Reckoning Is Coming", False),
    ("SPCX", "SPACE EXPLORATION TECHNOLOGIES CORP", "spacex", "gazetteer", "SpaceX wins approval", True),
    ("T", "AT&T INC.", "at and t", "gazetteer", "Spectrum buy under fire from AT&amp;T", True),
    ("HPE", "Hewlett Packard Enterprise Co", "hpe", "gazetteer", "SAS adds AI capabilities with HPE", True),
    ("NVDA", "NVIDIA CORP", None, None, "Nvidia's CEO testifies", True),                                 # a source that gives no matched words
])
def test_company_named(ticker, name, mention, method, headline, named):
    it = dict(ticker=ticker, headline=headline, mention=mention, method=method, subject=False)
    assert intraday.company_named(it, name) is named


def test_a_company_site_release_needs_no_name_in_its_title():
    it = dict(ticker="EXE", headline="Third Quarter Results", mention="expandenergy.com", method="subject_hint", subject=True)
    assert intraday.company_named(it, "EXPAND ENERGY Corp")
    assert not intraday.company_named({**it, "subject": False}, "EXPAND ENERGY Corp")


def test_wrong_company_raises_no_alert_and_is_counted(loop):
    wrong = dict(article("utilities", "HON", "Underground Utilities", 5), mention="utilities", method="gazetteer", subject=False)
    right = dict(article("honeywell", "HON", "Honeywell raises its outlook", 5), mention="honeywell", method="gazetteer", subject=False)
    alerts, state = loop([wrong, right])
    assert [a["id"] for a in alerts] == ["sofo:honeywell"] and state["skipped"]["mismatch"] == 1


def test_alerts_waiting_for_a_mark_are_not_dropped(loop):
    loop([])
    rows = [dict(stored(str(i), "Wire", "2026-12-01T15:00:00Z", "2026-12-01T15:01:00Z", 0.01), done=i != 1) for i in range(intraday.ALERTS_KEPT + 3)]
    intraday._save(rows, intraday._state())
    kept = [a["id"] for a in intraday._alerts()]
    assert kept[:2] == ["1", "3"] and len(kept) == intraday.ALERTS_KEPT + 1


def finished(i, seen_at, ret):
    return stored(f"w{i}", "Wire", seen_at, seen_at, ret, done=True, checked=True, entry=dict(kind="live", time=seen_at, price=100.0, spy=500.0))


def test_finished_results_stay_in_the_scorecard(loop, monkeypatch):
    loop([])
    monkeypatch.setattr(intraday, "ALERTS_KEPT", 10)
    rows = [finished(i, "2026-12-01T15:00:00Z", (i % 7 - 2) / 100) for i in range(40)]
    want = intraday.scorecard(rows)
    intraday._save(rows, intraday._state())
    assert len(intraday._alerts()) == 10 and len((intraday.DIR / "results.jsonl").read_text().splitlines()) == 30

    def same():
        got = intraday.scorecard()
        assert got["rows"][0] == pytest.approx(want["rows"][0]) and {**got, "rows": 0} == {**want, "rows": 0}
    same()
    same()                                                              # counted once, however often it is read
    (intraday.DIR / "totals.json").unlink()
    same()                                                              # and the same when counted afresh


def test_a_crash_while_storing_results_counts_none_twice(loop, monkeypatch):
    loop([])
    monkeypatch.setattr(intraday, "ALERTS_KEPT", 2)
    rows = [finished(i, "2026-12-01T15:00:00Z", 0.01) for i in range(6)]
    intraday._archive(rows[:3])
    with (intraday.DIR / "results.jsonl").open("a") as f:
        f.write(json.dumps(rows[3])[:40])                               # stopped in the middle of the fourth
    intraday._save(rows, intraday._state())                             # alerts.json still held all six
    assert intraday.scorecard()["alerts"] == 6


def test_alerts_young_enough_to_have_copies_are_kept(loop, monkeypatch):
    loop([])
    monkeypatch.setattr(intraday, "ALERTS_KEPT", 1)
    intraday._save([finished(1, "2026-12-01T15:00:00Z", 0.01), finished(2, "2026-12-14T15:00:00Z", 0.01), finished(3, "2026-12-15T15:00:00Z", 0.01)],
                   intraday._state())
    assert [a["id"] for a in intraday._alerts()] == ["w2", "w3"]


def test_ticker_used_as_an_acronym_raises_no_alert(loop):
    alerts, state = loop([article(1, "AEO", "What Is Answer Engine Optimization (AEO)?", 5),
                          article(2, "AEO", "Your Navigation Is an AEO Strategy", 5, "Most American publishers do not know it yet."),
                          article(3, "AEO", "AEO lifts its outlook", 5, "American Eagle Outfitters raised guidance."),
                          article(4, "AEO", "Retailer (NYSE: AEO) lifts its outlook", 5)])
    assert [a["id"] for a in alerts] == ["sofo:3", "sofo:4"] and state["skipped"]["mismatch"] == 2
    assert intraday.scorecard(alerts)["alerts"] == 2                 # accepted on its opening text: not judged again without it


@pytest.mark.parametrize("ticker,name,headline,wrong", [
    ("UTI", "UNIVERSAL TECHNICAL INSTITUTE INC", "FDA warnings delayed lifesaving UTI treatment", True),
    ("CLX", "CLOROX CO /DE/", "Maersk CLX service leaves San Antonio", True),
    ("T", "AT&T INC.", "T-Mobile looks at a new plan", True),
    ("T", "AT&T INC.", "Taara eyes US enterprise market after AT&amp;T test", False),
    ("AEO", "AMERICAN EAGLE OUTFITTERS INC", "Why AEO stock fell today", False),
    ("AEO", "AMERICAN EAGLE OUTFITTERS INC", "Investors sue over $AEO losses", False),
    ("AIG", "AMERICAN INTERNATIONAL GROUP, INC.", "AIG names a new chief", False),
    ("IBM", "INTERNATIONAL BUSINESS MACHINES CORP", "IBM buys a data company", False),
    ("KBR", "KBR, INC.", "KBR wins a Navy contract", False),
    ("HON", "HONEYWELL INTERNATIONAL INC", "Tips for a smooth move", False),       # no ticker in it: not this check's call
])
def test_acronym_mismatch(ticker, name, headline, wrong):
    assert intraday.acronym_mismatch(ticker, name, headline) is wrong


def test_filings_held_overnight_by_the_sec_are_still_news(loop):
    """Accepted after 17:30, a filing is first readable at 06:00 on the SEC's next working day."""
    at = lambda s: intraday.public_at("SEC filing", s)
    assert at("2026-12-15T15:58:00Z") == pd.Timestamp("2026-12-15T15:58:00Z")       # in the day: at once
    assert at("2026-12-12T01:49:44Z") == pd.Timestamp("2026-12-14T11:00:00Z")       # Friday 20:49 -> Monday 06:00
    assert at("2026-12-24T23:00:00Z") == pd.Timestamp("2026-12-28T11:00:00Z")       # over Christmas
    seen = pd.Timestamp("2026-12-14T11:03:40Z")
    assert intraday.why_not_news(filing(1, "2026-12-12T01:49:44Z"), "", seen) is None
    assert intraday.why_not_news(filing(1, "2026-12-12T01:49:44Z"), "", seen + pd.Timedelta(hours=2)) == "stale"
    alerts, _ = loop(filings=[filing("now", "2026-12-15T15:58:00Z"), filing("old", "2026-12-14T15:00:00Z")])
    assert [a["id"] for a in alerts] == ["sec:now"]


def test_scorecard_leaves_out_stored_stale_alerts_and_keeps_the_records(loop):
    seen = "2026-12-14T16:00:00+00:00"
    old = [stored("sec:1", "SEC filing", "2026-12-14T15:58:00+00:00", seen, 0.01),
           stored("sec:2", "SEC filing", "2026-12-14T15:56:00+00:00", seen, 0.03),
           stored("sofo:1", "Wire", "2026-06-15T10:00:00+00:00", seen, -0.50),
           stored("sofo:2", "Wire", "2026-12-14T15:30:00+00:00", seen, -0.50, headline="HON is slang for honey", ticker="HON")]
    old[3]["name"] = "SOME OTHER CO"
    before = json.dumps(old)
    sc = intraday.scorecard(old)
    assert sc["alerts"] == 2 and sc["left_out"] == {"stale": 1, "mismatch": 1} and sc["median_lag_s"] == 180
    row, = sc["rows"]
    assert row["n"] == 2 and row["mean_bp"] == pytest.approx(200)
    kept, _ = loop(alerts=old)                                       # a cycle later every record is still there, unchanged
    assert json.dumps(kept) == before


def test_published_page_says_what_was_left_out(loop, tmp_path, monkeypatch):
    monkeypatch.setattr(intraday, "ARTIFACT_DIR", tmp_path)
    loop([article("old", "HON", "Honeywell opens a plant", 600)],
         alerts=[stored("sofo:1", "Wire", "2026-06-15T10:00:00+00:00", "2026-12-14T16:00:00+00:00", -0.5)])
    out = intraday.publish()
    assert out["max_age_min"] == intraday.MAX_AGE_MIN and out["skipped"]["stale"] == 1
    assert [a["left_out"] for a in out["alerts"]] == ["stale"] and out["scorecard"]["median_lag_s"] is None
    assert "left_out" not in intraday._alerts()[0]


# ---- the entry price: a fake Yahoo with prints before, in and after two sessions (Tuesday 15 and Wednesday 16 December)

def ny(day, clock):
    return pd.Timestamp(f"2026-12-{day} {clock}", tz="America/New_York")


PRINTS = dict(                                        # HON jumps overnight on Tuesday evening's news
    HON=[(ny(14, "15:55"), 100), (ny(15, "09:30"), 102), (ny(15, "11:00"), 103), (ny(15, "11:30"), 104), (ny(15, "15:55"), 105),
         (ny(15, "17:30"), 118), (ny(16, "08:00"), 119), (ny(16, "09:30"), 120), (ny(16, "15:55"), 126)],
    SPY=[(ny(14, "15:55"), 500), (ny(15, "09:30"), 500), (ny(15, "11:00"), 500), (ny(15, "11:30"), 500), (ny(15, "15:55"), 505),
         (ny(16, "09:30"), 510), (ny(16, "15:55"), 515.1)])


@pytest.fixture
def market(loop, monkeypatch):
    """at(time, filings): one cycle of the loop at that time, through the real live.quotes. Returns the alerts."""
    clock, asked = {}, []

    class Yahoo:
        def get(self, url, params):
            now, sym = clock["now"], url.split("/")[-1]
            asked.append(sym)
            day = now.tz_convert("America/New_York").day
            start, end = ny(day, "09:30"), ny(day, "16:00")
            done = [(t, p) for t, p in PRINTS.get(sym, PRINTS["HON"]) if t <= now]
            today = [(t, p) for t, p in done if t.tz_convert("America/New_York").day == day]
            regular = [(t, p) for t, p in done if ny(t.day, "09:30") <= t < ny(t.day, "16:00")]
            before = [p for t, p in regular if t < start]
            body = dict(meta=dict(regularMarketPrice=regular[-1][1], regularMarketTime=regular[-1][0].timestamp(), previousClose=(before or [100])[-1],
                                  currentTradingPeriod=dict(regular=dict(start=start.timestamp(), end=end.timestamp()))),
                        timestamp=[int(t.timestamp()) for t, _ in today],
                        indicators=dict(quote=[dict(open=[p for _, p in today], close=[p for _, p in today])]))
            return type("R", (), dict(status_code=200, json=lambda self: dict(chart=dict(result=[body]))))()

    monkeypatch.setattr(intraday.live, "quotes", REAL_QUOTES)
    monkeypatch.setattr(intraday.live, "_http", Yahoo)
    monkeypatch.setattr(intraday.live, "budget", None)               # the loop runs without the API and its limit
    monkeypatch.setattr(intraday.live.time, "time", lambda: clock["now"].timestamp())
    monkeypatch.setattr(intraday, "_now", lambda: clock["now"].tz_convert("UTC"))
    monkeypatch.setattr(intraday, "sofo_items", lambda state=None: [])
    intraday._save([], dict(seen=["earlier"], started=NOW.isoformat()))

    def at(day, time, *filings):
        clock["now"] = ny(day, time)
        intraday.live._cache.clear()
        asked.clear()
        monkeypatch.setattr(intraday, "edgar_items", lambda: [filing(i, clock["now"].isoformat()) for i in filings])
        intraday.poll({})
        intraday.mark()
        return intraday._alerts()
    at.asked = asked
    yield at
    intraday.live._cache.clear()


REAL_QUOTES = intraday.live.quotes


def test_seen_after_the_close_enters_at_the_next_open(market):
    a, = market(15, "16:10", 1)
    assert a["state"] == "closed" and a["price"] == 105 and a["entry"] is None            # 105 is from before the news
    for day, time in ((15, "17:35"), (15, "19:58"), (16, "08:30")):                       # nor is a thin print outside hours an entry
        a, = market(day, time)
        assert a["entry"] is None and a["marks"] == {}
    a, = market(16, "09:32")
    assert a["entry"] == dict(kind="open", time="2026-12-16T14:30:00+00:00", price=120, spy=510) and a["marks"] == {}
    assert a["price"] == 105                                                              # what was seen stays on record
    a, = market(16, "16:02")
    assert a["done"] and set(a["marks"]) == {"close"}
    assert a["marks"]["close"]["ret"] == pytest.approx(126 / 120 - 1)                     # not 126 / 105: the gap was not tradable
    assert a["marks"]["close"]["rel"] == pytest.approx(126 / 120 - 515.1 / 510)
    row, = [r for r in intraday.scorecard()["rows"] if r["rule"] == "first_move"]
    assert row["n"] == 1 and row["mean_bp"] == pytest.approx((126 / 120 - 515.1 / 510) * 1e4)


def test_seen_before_the_open_enters_at_that_days_open(market):
    a, = market(16, "08:30", 1)
    assert a["state"] == "pre" and a["price"] == 119 and a["entry"] is None
    a, = market(16, "09:40")
    assert a["entry"]["kind"] == "open" and a["entry"]["price"] == 120
    a, = market(16, "16:02")
    assert a["marks"]["close"]["ret"] == pytest.approx(126 / 120 - 1)


def test_seen_in_the_session_enters_at_the_live_price(market):
    a, = market(15, "11:00", 1)
    assert a["entry"] == dict(kind="live", time="2026-12-15T16:00:00+00:00", price=103, spy=500)
    a, = market(15, "11:31")
    assert a["marks"]["m30"]["ret"] == pytest.approx(104 / 103 - 1)
    a, = market(15, "12:01")
    a, = market(15, "16:02")
    assert set(a["marks"]) == {"m30", "m60", "close"}
    assert a["marks"]["close"]["rel"] == pytest.approx(105 / 103 - 505 / 500)


def test_holiday_has_no_entry(market, monkeypatch):
    """On a day without trades the clock says "open", but the price is from the last session."""
    monkeypatch.setitem(PRINTS, "HON", PRINTS["HON"][:1])
    monkeypatch.setitem(PRINTS, "SPY", PRINTS["SPY"][:1])
    a, = market(15, "11:00", 1)
    assert a["state"] == "open" and a["entry"] is None
    assert market(15, "16:02")[0]["marks"] == {}


def test_quote_taken_as_the_session_ends_is_not_a_live_entry():
    x = dict(price=105, open=102, state="open", time=ny(15, "15:59").isoformat(), opens_at=ny(15, "09:30").isoformat(), closes_at=ny(15, "16:00").isoformat())
    assert intraday._live_entry(x, dict(price=505), ny(15, "15:59")) and not intraday._live_entry(x, dict(price=505), ny(15, "16:00"))


def test_stored_alerts_without_a_tradable_price_are_not_results(loop, tmp_path, monkeypatch):
    sec = lambda i, clock, state, ret: stored(f"sec:{i}", "SEC filing", ny(14, clock).isoformat(), ny(14, clock).isoformat(), ret, state=state)
    old = [sec(1, "08:00", "pre", 0.5), sec(2, "11:00", "open", 0.02), sec(3, "16:30", "closed", 0.5)]
    sc = intraday.scorecard(old)
    assert sc["alerts"] == 3 and sc["no_entry"] == 2 and sc["left_out"] == {"stale": 0, "mismatch": 0}
    row, = sc["rows"]
    assert row["n"] == 1 and row["mean_bp"] == pytest.approx(200)
    for a in old:
        a["done"] = True
    before = json.dumps(old)
    loop(alerts=old)
    intraday.mark()
    assert json.dumps(intraday._alerts()) == before
    monkeypatch.setattr(intraday, "ARTIFACT_DIR", tmp_path)
    assert [a["left_out"] for a in intraday.publish()["alerts"]] == ["no_entry", None, "no_entry"]


def test_every_waiting_alert_is_priced_against_spy(market, monkeypatch):
    """live.quotes answers 60 symbols: SPY and the rest must not fall off the end on a busy evening."""
    market(15, "16:10", 1)
    one, = intraday._alerts()
    intraday._save([dict(one, id=str(i), ticker=f"T{i}") for i in range(150)], intraday._state())
    alerts = market(16, "09:32")
    assert len(alerts) == 150 and all(a["entry"]["spy"] == 510 for a in alerts)
    market(16, "12:00")
    assert market.asked == ["SPY"]                                                        # nothing to write down at noon
    assert all(a["marks"]["close"]["rel"] == pytest.approx(126 / 120 - 515.1 / 510) for a in market(16, "16:02"))


def test_results_never_compared_with_the_market_are_left_out():
    def sec(i, ret, rel, **more):
        a = stored(f"sec:{i}", "SEC filing", ny(14, "11:00").isoformat(), ny(14, "11:00").isoformat(), rel, **more)
        a["marks"]["close"]["ret"] = ret
        return a
    live_entry = dict(kind="live", time=ny(14, "11:00").isoformat(), price=100.0, spy=500.0)
    flat = sec(3, 0.04, 0.04, entry=live_entry)                       # since entries exist: the market really did not move
    sc = intraday.scorecard([sec(1, 0.5, 0.5), sec(2, 0.03, 0.02), flat])
    row, = sc["rows"]
    assert sc["alerts"] == 3 and sc["no_market"] == 1
    assert row["n"] == 2 and row["mean_bp"] == pytest.approx(300)
    assert [intraday.why_not_counted(a) for a in (sec(1, 0.5, 0.5), sec(2, 0.03, 0.02), flat)] == ["no_market", None, None]


def test_copies_of_a_story_raise_one_alert(loop, tmp_path, monkeypatch):
    first = [{**article("a", "HON", "Honeywell wins an order", 5), "story": "s1"},
             {**article("b", "HON", "Honeywell lands $2B order", 4), "story": "s1"},              # same story, reworded
             article("c", "HON", "Honeywell Wins an Order!", 3),                                  # same headline, not grouped yet
             {**article("d", "AEO", "American Eagle wins an order", 3), "story": "s1"},           # same story, another company
             {**article("e", "HON", "Honeywell names a chief", 2), "story": "s2"}]
    alerts, state = loop(first)
    assert [a["id"] for a in alerts] == ["sofo:a", "sofo:d", "sofo:e"] and state["skipped"]["repeat"] == 2
    later, state = loop([{**article("f", "HON", "Honeywell order confirmed", 1), "story": "s1"}], alerts=alerts)
    assert len(later) == 3 and state["skipped"]["repeat"] == 1                                    # and on a later cycle
    monkeypatch.setattr(intraday, "ARTIFACT_DIR", tmp_path)
    assert intraday.publish()["skipped"] == {"stale": 0, "mismatch": 0, "repeat": 1}


def test_two_filings_with_the_same_label_are_two_alerts(loop):
    at = (NOW - pd.Timedelta(minutes=2)).isoformat()
    alerts, _ = loop(filings=[filing(1, at), filing(2, at)])
    assert len(alerts) == 2
