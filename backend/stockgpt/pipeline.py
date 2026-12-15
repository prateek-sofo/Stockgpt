"""End-to-end run: load -> features -> walk-forward backtest -> final model -> morning scan ->
per-ticker profiles -> JSON artifacts consumed by the API/UI.

    python -m stockgpt.pipeline            # full run
    python -m stockgpt.pipeline --scan     # only refit + morning scan (daily job, ~1 min)
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import horizon, longterm
from .accuracy import per_ticker as accuracy_per_ticker, summary as accuracy_summary
from .backtest import (deflated_sharpe, build_signals, calibration, deciles, information_coefficient, monte_carlo,
                       monthly_returns, simulate, stats, walk_forward)
from .config import ARTIFACT_DIR, DATA_DIR, SETTINGS
from .data.loader import load_all
from .features import ET, TRAITS, _assign_sessions, build_panel, feature_columns, score_news
from .models.ticker_model import HierarchicalModel
from .options import bs_price
from .scanner import run_scan
from .universe import liquid_mask


def _clean(o):
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else round(float(o), 6)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp,)):
        return str(o.date())
    return o


def _write(name: str, obj) -> None:
    path = ARTIFACT_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_clean(obj), separators=(",", ":")))


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def data_notes(panel, tables, source) -> list[dict]:
    """What the backtest could not measure with the data it had. Shown on the Backtest page."""
    notes = []
    if source == "synthetic":
        notes.append(dict(level="warn", text="Synthetic demo market: results describe the generator, not real markets."))
        return notes
    if not len(tables.get("news", [])):
        notes.append(dict(level="warn", text="No news feed connected: the model ran on prices, fundamentals and "
                          "earnings dates only. Connect Sofo World news (db-1 or the S3 export) for the news signal."))
    if panel.attrs.get("iv_source") == "estimated":
        notes.append(dict(level="warn", text="No historical options prices: IV is estimated from realised volatility. "
                          "Option results are indicative; the earnings-straddle strategy is disabled because its edge "
                          "(realised minus implied move) cannot be measured with an estimated implied move."))
    from .config import DATA_DIR
    if not (DATA_DIR / "sofo_relationships.parquet").exists():
        notes.append(dict(level="info", text="Sofo World competitor graph not connected: competitors are SEC "
                          "industry peers and return-correlation peers. The graph's membership is today's when connected."))
    notes.append(dict(level="info", text="Macro and political world (policy uncertainty, geopolitical risk, rates, "
                      "credit, VIX, dollar, oil) was tested in the holdout ablation: it did not forecast next-session "
                      "market or stock-relative direction, so it is shown as context and not used by the stock model."))
    notes.append(dict(level="info", text="Survivorship bias: the universe is today's SEC-listed companies, so stocks "
                      "that were delisted (bankruptcies, acquisitions) are missing. Real results would be lower."))
    notes.append(dict(level="info", text="Earnings surprise is measured against the same quarter a year earlier "
                      "(no consensus estimates)."))
    return notes


def data_used(tables: dict, scan_date) -> list[dict]:
    """Every input behind a scan, with the dates it covers. Shown on the Today page."""
    scan = pd.Timestamp(scan_date)
    out = []
    def row(name, what, through, status="ok", note=""):
        out.append(dict(source=name, what=what, through=str(pd.Timestamp(through).date()) if through is not None and pd.notna(through) else None,
                        status=status, note=note))
    from .config import DATA_DIR
    import json as _json
    sj = DATA_DIR / "sources.json"
    src = _json.loads(sj.read_text()) if sj.exists() else {}
    sofo = lambda k, direct: f"Sofo World ({direct})" if src.get(k) == "Sofo World" else f"{direct}, read directly until Sofo World supplies it"
    px = tables["prices"]
    known = px[px["date"] < scan]["date"].max() if len(px) else None
    from .sources.alltickers import coverage
    cov = coverage(px[px["date"] < scan]) if len(px) else dict(ok=True, note="")
    row("Daily prices", "Yahoo Finance, split- and dividend-adjusted", known, "ok" if cov["ok"] else "partial",
        f"last close before the scan; {cov['note']}")
    has_pre = "premarket" in px and px.loc[px["date"] == scan, "premarket"].notna().any()
    row("Premarket prices", "Yahoo Finance, last trade before 09:00 ET", scan if has_pre else None,
        "ok" if has_pre else "missing", "" if has_pre else "not loaded: opening gaps are not used")
    news = tables.get("news")
    if news is not None and len(news):
        ts = pd.to_datetime(news["published_at"], utc=True).dt.tz_convert(ET)
        cutoff = (scan + pd.Timedelta(hours=9)).tz_localize(ET)
        seen = ts[ts < cutoff]
        start = (known + pd.Timedelta(hours=16)).tz_localize(ET) if known is not None else cutoff - pd.Timedelta(days=1)
        n_window = int(((ts >= start) & (ts < cutoff)).sum())
        row("Company news", "Sofo World articles and events", seen.max() if len(seen) else None, "ok" if n_window else "stale",
            f"{n_window:,} articles between {start:%a %b %d %H:%M} and {cutoff:%a %b %d %H:%M} ET; "
            f"latest {seen.max():%b %d %H:%M} ET; history from {ts.min():%Y-%m-%d}" if len(seen) else "no articles before the scan")
    else:
        row("Company news", "Sofo World articles and events", None, "missing", "not connected: no news was used for these ideas")
    hp, fp = DATA_DIR / "headlines.parquet", DATA_DIR / "filings.parquet"
    if hp.exists():
        h = pd.read_parquet(hp, columns=["ticker", "published_at"])
        h = h[~h["ticker"].str.startswith("_")]
        row("News headlines", "Sofo World articles" if src.get("news") == "Sofo World" else "Yahoo Finance headlines, read directly until Sofo World supplies them", h["published_at"].max().tz_convert(ET).tz_localize(None), "context",
            f"{h['ticker'].nunique():,} stocks; " + ("the same articles, shown and summarised on each stock page" if src.get("news") == "Sofo World"
                                                    else "shown and summarised on each stock page, not used to rank (the model has no headline history to learn from yet)"))
    if fp.exists():
        fl = pd.read_parquet(fp, columns=["ticker", "date"])
        last = fl["date"].max()
        row("SEC filings", sofo("filings", "EDGAR filings by listed companies"), last, "context",
            f"{int((fl['date'] == last).sum()):,} filings on the latest day; shown on Market and stock pages. Earnings filings feed the model through the earnings dates below")
    e = tables.get("earnings")
    if e is not None and len(e):
        past = e[pd.to_datetime(e["report_date"]) <= scan]
        row("Earnings dates", sofo("earnings", "SEC 8-K item 2.02"), past["report_date"].max() if len(past) else None)
    f = tables.get("fundamentals")
    if f is not None and len(f):
        row("Company financials", sofo("financials", "SEC quarterly filings, dated by filing day"), f[pd.to_datetime(f["report_date"]) < scan]["report_date"].max())
    op = tables.get("options")
    if op is not None and len(op):
        row("Option prices", "recorded daily snapshots", op[pd.to_datetime(op["date"]) < scan]["date"].max(), "partial",
            "real where recorded, estimated elsewhere")
    else:
        row("Option prices", "implied volatility", None, "estimated", "estimated from recent price swings; no option price history")
    mp = DATA_DIR / "macro_raw.parquet"
    if mp.exists():
        m = pd.read_parquet(mp).dropna(how="all")
        row("Rates, volatility, political risk", "FRED, policy-uncertainty and geopolitical-risk indexes",
            m[m.index < scan].index.max(), "context", "shown as context; not used to rank stocks")
    rel = DATA_DIR / "sofo_relationships.parquet"
    row("Competitor links", "Sofo World competitor / customer / supplier graph" if rel.exists() else "SEC industry codes and price co-movement",
        known, "ok" if rel.exists() else "partial", "" if rel.exists() else "Sofo World graph not connected: using industry and co-movement peers")
    return out


def score_all(model, core: set[str], days: int = 760) -> dict:
    """The trained model's view of every listed stock that trades, not only the ones it is tested on.
    Builds the same features over a recent window for the wide universe, scores the session being
    scanned, and ranks each stock among all of them."""
    from .sessions import add_pending_session
    from .sources.assemble import WIDE, assemble
    from .sources.snapshots import load as load_snap
    raw = pd.read_parquet(DATA_DIR / "prices_raw.parquet", columns=["date"])
    start = (pd.to_datetime(raw["date"]).max() - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    del raw
    tables = assemble(start=start, **WIDE)
    from .data.loader import _normalise
    tables = {name: _normalise(name, df) for name, df in tables.items()}
    tables["prices"] = add_pending_session(tables["prices"], load_snap("premarket"))
    panel = build_panel(tables)
    last = panel.index.get_level_values("date").max()
    today = panel.xs(last, level="date", drop_level=False)
    del panel
    from .universe import liquid_mask
    preds = model.predict(today)
    df = pd.DataFrame(dict(mu=preds["mu"].values, liquid=liquid_mask(today).values), index=today.index.get_level_values("ticker"))
    df = df[df["mu"].notna()]
    df["pct"] = df["mu"].rank(pct=True)
    rows = {t: dict(pct=round(float(r.pct), 4), lean="up" if r.pct >= 0.8 else "down" if r.pct <= 0.2 else "neutral",
                    liquid=bool(r.liquid), tested=t in core) for t, r in df.iterrows()}
    out = dict(date=str(last.date()), scored=len(rows), tested=int(sum(v["tested"] for v in rows.values())),
               liquid=int(sum(v["liquid"] for v in rows.values())), stocks=rows,
               note="pct is where the model ranks the stock among all scored stocks for this session (1 = strongest). "
                    "'tested' stocks have a walk-forward record; the others are scored by the same model without one.")
    _write("scores.json", out)
    return out


def rescore(preds: pd.DataFrame, outcome: pd.Series) -> tuple[pd.DataFrame, float | None]:
    """Put the long-history model's scores into a stored backtest made before they existed, and redo the
    probabilities: each year's are scaled by how scores and outcomes related in earlier years only."""
    from scipy.stats import norm
    new = horizon.lookup(preds.index)
    if new is None:
        return preds, None
    ok = new["mu"].notna().values
    if np.allclose(preds["mu"].values[ok], new["mu"].values[ok], atol=1e-6):
        return preds, None
    preds = preds.copy()
    preds.loc[ok, "mu"], preds.loc[ok, "mu5"] = new["mu"].values[ok], new["mu5"].values[ok]
    mu, z = preds["mu"].values, outcome.reindex(preds.index).values
    year, good = preds.index.get_level_values("date").year.values, np.isfinite(z)
    slope = 1.0
    s = preds["exp_absz"].values * np.sqrt(np.pi / 2)
    preds["p_up"] = norm.cdf(mu / s)
    for y in np.unique(year):
        k = good & (year < y)
        if k.sum() >= 2000:
            slope = float(np.clip(np.dot(mu[k], z[k]) / np.dot(mu[k], mu[k]), 0.0, 2.0))
        r = year == y
        preds.loc[r, "p_cal"] = np.clip(norm.cdf(slope * mu[r] / s[r]), 0.02, 0.98)
    return preds, slope


def final_model(panel, features, cal_slope, max_rows: int = 3_000_000):
    last = panel.index.get_level_values("date").max()
    # the training target must travel with the features: without it the model silently fell back to the
    # raw open-to-close move, so the live model was not the one the backtest tested
    keep = [c for c in panel.columns if c in set(features) | {"z_oc", "y_dir", "r_oc", "sig_d", "z5_x", SETTINGS.model.target}]
    assert SETTINGS.model.target in keep, f"target {SETTINGS.model.target} is not in the panel"
    train = panel.loc[panel.index.get_level_values("date") < last, keep]
    from .learn import policy
    if policy()["train_sessions"]:                         # learning policy: recent sessions only
        d = train.index.get_level_values("date").unique().sort_values()
        train = train[train.index.get_level_values("date") >= d[max(0, len(d) - policy()["train_sessions"])]]
    train = train.iloc[-max_rows:] if len(train) > max_rows else train      # most recent rows (memory)
    m = HierarchicalModel(features).fit(train)
    del train
    m.cal_slope = cal_slope
    return m


def _num(row, col, fn=float):
    v = row.get(col, np.nan)
    return fn(v) if pd.notna(v) else None


def _row_stats(row) -> dict:
    lov = row.get("log_opt_vol20", np.nan)
    return dict(rv20=_num(row, "rv20"), iv30=_num(row, "iv30"), iv_rank=_num(row, "iv_rank"),
                adv=float(10 ** row["log_adv20"]) if pd.notna(row.get("log_adv20")) else None,
                opt_vol=float(10 ** lov - 1) if pd.notna(lov) else None,
                spread=_num(row, "atm_spread"), days_to_earn=_num(row, "days_to_earn", int),
                hist_earn_move=_num(row, "hist_earn_move"))


def ticker_profiles(panel, sig, trades, tables, model, acc_detail=None):
    meta = tables["tickers"].set_index("ticker")
    news = score_news(tables["news"])
    dates = panel.index.get_level_values("date").unique().sort_values()
    news = _assign_sessions(news, dates)
    last = dates[-1]
    latest = panel.xs(last, level="date")
    lm = liquid_mask(panel).xs(last, level="date")
    index = []
    by_tk = {tk: g.droplevel("ticker") for tk, g in panel.groupby(level="ticker")}
    sig_tk = {tk: g.droplevel("ticker") for tk, g in sig.groupby(level="ticker")}
    news_tk = dict(tuple(news.groupby("ticker"))) if len(news) else {}
    for tk, p in by_tk.items():
        s = sig_tk.get(tk)
        hist = p.tail(260)
        prices = [dict(d=str(d.date()), o=r.open_px, h=r.high_px, l=r.low_px, c=r.close_px,
                       s=r.news_on_wsent, n=int(r.news_on_count), e=int(r.is_earnings))
                  for d, r in hist.iterrows() if pd.notna(r.close_px)]
        nn = news_tk.get(tk, news.iloc[:0]).sort_values("published_at", ascending=False).head(60)
        nitems = [dict(t=r.published_at.tz_convert(ET).strftime("%Y-%m-%d %H:%M"), h=r.headline,
                       s=float(r.sentiment), m=float(r.magnitude), e=r.event, src=getattr(r, "source", ""),
                       d=str(r.date.date()), on=bool(r.overnight))
                  for r in nn.itertuples()]
        traits = p[[f"tr_{f}" for f in TRAITS if f"tr_{f}" in p]].iloc[::5]
        trait_hist = [dict(d=str(d.date()), **{k[3:]: float(v) for k, v in r.items()}) for d, r in traits.iterrows()]
        # earnings history: implied (pre-event straddle) vs realised close-to-close move
        er = p[p["is_earnings"] == 1]
        earn = []
        for d, r in er.iterrows():
            if pd.isna(r.prev_close) or pd.isna(r.close_px):
                continue
            iv = r.ivw_prev if pd.notna(r.ivw_prev) else r.iv30
            mid = bs_price(r.prev_close, r.prev_close, 7 / 365, iv, 0.045, True) + \
                bs_price(r.prev_close, r.prev_close, 7 / 365, iv, 0.045, False)
            earn.append(dict(d=str(d.date()), implied=float(mid / r.prev_close), actual=float(abs(r.r_cc)),
                             signed=float(r.r_cc), surprise=float(r.eps_surprise) if pd.notna(r.eps_surprise) else None))
        perf = {}
        if s is not None and len(s):
            ok = s["z_oc"].notna()
            ss = s[ok]
            conf = ss[ss["conf"] >= SETTINGS.risk.min_edge_prob]
            perf = dict(days=int(len(ss)), ic=float(ss["mu"].corr(ss["z_oc"], method="spearman")),
                        hit_all=float(ss["hit"].mean()), hit_conf=float(conf["hit"].mean()) if len(conf) else None,
                        n_conf=int(len(conf)),
                        signal_ret_bps=float((np.sign(ss["mu"]) * ss["r_oc"]).mean() * 1e4))
            tt = trades[trades["ticker"] == tk] if len(trades) else trades
            perf["trades"] = {st: dict(n=int(len(g)), win=float((g["ret"] > 0).mean()), pnl=float(g["pnl"].sum()))
                              for st, g in tt.groupby("strategy")} if len(tt) else {}
            perf["recent_trades"] = tt.tail(25).to_dict("records") if len(tt) else []
        row = latest.loc[tk] if tk in latest.index else None
        prof = dict(
            ticker=tk, name=meta.at[tk, "name"], sector=meta.at[tk, "sector"],
            market_cap=float(meta.at[tk, "market_cap"]) if "market_cap" in meta else None,
            liquid=bool(lm.get(tk, False)), prices=prices, news=nitems, traits=trait_hist,
            earnings=earn, performance=perf, accuracy=(acc_detail or {}).get(tk),
            model=model.ticker_model(row) if row is not None else {},
            stats=_row_stats(row) if row is not None else {},
        )
        _write(f"tickers/{tk}.json", prof)
        index.append(dict(ticker=tk, name=prof["name"], sector=prof["sector"], liquid=prof["liquid"],
                          price=prices[-1]["c"] if prices else None,
                          chg=float(p["r_cc"].iloc[-1]) if len(p) else None,
                          rv20=prof["stats"].get("rv20"), iv30=prof["stats"].get("iv30"),
                          adv=prof["stats"].get("adv"), opt_vol=prof["stats"].get("opt_vol"),
                          spread=prof["stats"].get("spread"), days_to_earn=prof["stats"].get("days_to_earn"),
                          news_drift=prof["model"].get("news_on_wsent", {}).get("effective"),
                          gap_follow=prof["model"].get("gap_pre_z", {}).get("effective"),
                          ic=perf.get("ic"), hit=perf.get("hit_conf"),
                          spark=[x["c"] for x in prices[-60:]]))
    _write("universe.json", index)


def run(scan_only: bool = False, reuse: bool = False):
    t0 = time.time()
    log("loading data")
    tables, source = load_all()
    log(f"source={source}  tickers={len(tables['tickers'])}  news={len(tables['news'])}")
    last_close = tables["prices"]["date"].max()        # the last session with real prices, before any pending row
    if source == "user" and os.getenv("STOCKGPT_PENDING_SESSION", "1") == "1":
        # Scan the session that has not traded yet: it sees every article published since the last close.
        from .sessions import add_pending_session
        from .sources.snapshots import load as load_snap
        last = tables["prices"]["date"].max()
        tables["prices"] = add_pending_session(tables["prices"], load_snap("premarket"))
        log(f"last close {pd.Timestamp(last).date()}; scanning for {pd.Timestamp(tables['prices']['date'].max()).date()}")
    panel = build_panel(tables)
    feats = feature_columns(panel)
    if horizon.active():
        scored = horizon.scores().index.get_level_values("date").max()
        ahead = panel.index.get_level_values("date").max()
        log(f"ranking scores: long-history model through {scored.date()}"
            + ("" if scored >= ahead else f". WARNING: {ahead.date()} is not scored, so today's picks use the older model"))
    else:
        log("ranking scores: older model (run `python -m stockgpt.horizon full` for the long-history one)")
    from . import learn
    pol = learn.policy()
    if pol["drop_features"]:
        feats = [f for f in feats if f not in set(pol["drop_features"])]
        log(f"learning policy v{pol['version']}: dropped {', '.join(pol['drop_features'])}")
    log(f"panel {panel.shape}  features={len(feats)}")

    bt_path = ARTIFACT_DIR / "oos_predictions.parquet"
    if (scan_only or reuse) and bt_path.exists():
        preds = pd.read_parquet(bt_path)
        bt_json = ARTIFACT_DIR / "backtest.json"
        cal = json.loads(bt_json.read_text())["model"]["cal_slope"] if bt_json.exists() else 0.5
        if reuse and preds.index.nlevels == 2:
            preds = preds[preds.index.isin(panel.index)]
        preds, slope = rescore(preds, panel[SETTINGS.model.target])
        if slope is not None:
            cal = slope
            preds.to_parquet(bt_path)
            log(f"stored backtest rescored with the long-history model (calibration {cal:.2f})")
    else:
        log("walk-forward backtest")
        preds, info = walk_forward(panel, feats, progress=lambda a, b: log(f"  block {a}/{b}") if a % 5 == 0 else None)
        preds.to_parquet(bt_path)
        cal = info["last_model"].cal_slope

    sig = build_signals(panel, preds, slim=True)
    done = sig["r_oc"].notna().groupby(level="date").any()      # the pending session has no outcome yet: not a backtest day
    sig = sig[sig.index.get_level_values("date").isin(done[done].index)]
    vendor_iv = panel.attrs.get("iv_source", "vendor") == "vendor"
    res = simulate(sig, straddles=vendor_iv)
    curve, trades = res["curve"], res["trades"]
    log("final model + scan")
    model = final_model(panel, feats, cal)

    if not scan_only:
        strat = {}
        TRIALS = 45          # strategy / model variants tried on this data so far (ablation + research + sizing)
        for col, key in (("swing", "swing_5d"), ("stock", "stock_daytrade"), ("options", "options_daytrade"),
                         ("straddle", "earnings_straddle")):
            if col not in curve:
                continue
            strat[key] = stats(curve[col], trades[trades["strategy"] == key] if len(trades) else None)
            strat[key]["monthly"] = monthly_returns(curve, col)
            strat[key]["robustness"] = deflated_sharpe(curve[col], TRIALS)
        mc = {col: monte_carlo(curve, col, start=SETTINGS.risk.starting_capital) for col in ("options", "stock")}
        lt = longterm.backtest(panel)
        top_tickers = (sig[sig["liquid"] & sig["z_oc"].notna()].groupby(level="ticker")
                       .apply(lambda g: g["mu"].corr(g["z_oc"], method="spearman") if len(g) >= 60 else np.nan)
                       .dropna().sort_values())
        hz = horizon.report()
        _write("backtest.json", dict(
            holds=hz,
            period=dict(start=curve["date"].iloc[0], end=curve["date"].iloc[-1], days=len(curve)),
            strategies=strat, curve=curve.to_dict("records"),
            signal=dict(ic=information_coefficient(sig), calibration=calibration(sig), deciles=deciles(sig)),
            montecarlo=mc, longterm=lt,
            model=dict(cal_slope=cal, importances=hz["importances"] if hz else model.importances(), coefficients=model.coefficients(),
                       features=len(feats)),
            ticker_ic=dict(best=[dict(ticker=k, ic=float(v)) for k, v in top_tickers.tail(10)[::-1].items()],
                           worst=[dict(ticker=k, ic=float(v)) for k, v in top_tickers.head(10).items()],
                           dist=np.histogram(top_tickers.dropna(), bins=20)[0].tolist(),
                           edges=np.histogram(top_tickers.dropna(), bins=20)[1].tolist()),
            trades=trades.tail(800).to_dict("records") if len(trades) else [],
            costs=SETTINGS.costs.__dict__, risk=SETTINGS.risk.__dict__,
            data_notes=data_notes(panel, tables, source),
        ))
        _write("longterm.json", dict(ranking=longterm.current_ranking(panel, tables["tickers"]), backtest=lt))
        log("ticker profiles")
        acc_table, acc_detail = accuracy_per_ticker(sig)
        names = tables["tickers"].set_index("ticker")
        for row in acc_table:
            row["name"] = names.at[row["ticker"], "name"] if row["ticker"] in names.index else row["ticker"]
            row["sector"] = names.at[row["ticker"], "sector"] if row["ticker"] in names.index else ""
        idx_path = ARTIFACT_DIR / "indexfunds.json"
        _write("accuracy.json", dict(summary=accuracy_summary(acc_table), stocks=acc_table,
                                     index=json.loads(idx_path.read_text()) if idx_path.exists() else None,
                                     period=dict(start=curve["date"].iloc[0], end=curve["date"].iloc[-1])))
        ticker_profiles(panel, sig, trades, tables, model, acc_detail)

    brief = run_scan(panel, tables, model)
    brief["data_used"] = data_used(tables, brief["scan_date"])
    if source == "user" and (DATA_DIR / "prices_raw.parquet").exists():
        log("scoring every listed stock")
        try:
            sc = score_all(model, set(tables["tickers"]["ticker"]))
            brief["scored"] = dict(all=sc["scored"], tested=sc["tested"], liquid=sc["liquid"])
            log(f"  {sc['scored']:,} stocks scored for {sc['date']} ({sc['tested']:,} with a tested record)")
        except MemoryError:
            log("  skipped: not enough memory")
    brief["made_at"] = pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")      # when this scan was produced
    brief["ranking_model"] = (horizon.VERSION if horizon.active() and horizon.scores().index.get_level_values("date").max()
                              >= pd.Timestamp(brief["scan_date"]) else "base")
    _write("brief.json", brief)
    try:                                                   # the learning loop's record of this prediction
        sd = pd.Timestamp(brief["scan_date"])
        today = panel.xs(sd, level="date", drop_level=False)
        from .universe import liquid_mask
        frozen = learn.freeze(today, model.predict(today), feats, liquid_mask(today), sd, brief["made_at"])
        learn.keep_brief(brief)
        log(f"learning: snapshot {'saved' if frozen else 'skipped (made after the open)'}")
    except Exception as e:                                 # never block the picks
        log(f"learning snapshot failed: {e}")
    try:                                                   # high-confidence picks and every stock's plain-words read
        from . import picks as picks_
        sd = pd.Timestamp(brief["scan_date"])
        today = panel.xs(sd, level="date", drop_level=False)
        allp = pd.concat([preds[[c for c in ("mu", "mu5") if c in preds]],
                          picks_.predictions(panel)[[c for c in ("mu", "mu5") if c in preds]]])
        allp = allp[~allp.index.duplicated(keep="first")]
        allp = allp[allp.index.get_level_values("date") != sd]
        live = model.predict(today)                        # the scan day itself: the live model's scores
        allp = pd.concat([allp, live[[c for c in allp.columns if c in live]]]).sort_index()
        picks_.build(panel, allp, tables, log=log)
    except Exception as e:                                 # never block the scan
        import traceback
        log(f"picks failed: {e}\n{traceback.format_exc()}")
    dates = panel.index.get_level_values("date").unique()
    _write("meta.json", dict(source=source, generated_at=datetime.now(timezone.utc).isoformat(),
                             data_start=str(dates.min().date()), data_end=str(pd.Timestamp(last_close).date()),
                             tickers=int(len(tables["tickers"])), news=int(len(tables["news"])),
                             universe=brief["universe_size"], features=len(feats),
                             iv_source=panel.attrs.get("iv_source", "vendor"),
                             runtime_sec=round(time.time() - t0, 1),
                             config=dict(universe=SETTINGS.universe.__dict__, risk=SETTINGS.risk.__dict__,
                                         options=SETTINGS.options.__dict__)))
    log(f"done in {time.time() - t0:.0f}s -> {ARTIFACT_DIR}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true", help="refit final model and run the morning scan only")
    ap.add_argument("--reuse-backtest", action="store_true",
                    help="reuse artifacts/oos_predictions.parquet instead of re-running the walk-forward")
    args = ap.parse_args()
    run(scan_only=args.scan, reuse=args.reuse_backtest)
