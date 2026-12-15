"""The learning loop: grade every prediction, explain the misses, and change the model only when a fix
proves itself on data it never saw.

Why not "retrain on yesterday's mistakes"? Twenty picks a day is mostly noise: a model nudged after
every bad day chases that noise and gets worse. So the loop learns from every scored stock (about
2,500 a day, not 20), and nothing reaches the live model without beating it on a held-out period.

  freeze      (in the scan, before the open) every scored stock's score, features and flags for the session
  daily       after the close: grade the picks and the whole ranking; label each miss with its likely cause
  weekly      Sundays: which signals stopped working, where the model is wrong (sector, earnings, news,
              market sensitivity), then test a fixed menu of corrections on the last 60 sessions (purged,
              never trained on). The best one goes live only if it beats the current model in BOTH
              halves of that period. Every test counts as a trial against the deflated-Sharpe bar.

Files (artifacts/learn/): snapshots/<date>.parquet, briefs/<date>.json, days.parquet, picks.parquet,
feature_ic.parquet, policy.json (what the live model applies), report.json (the Learning page).

    python -m stockgpt.learn daily | weekly | report
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .config import ARTIFACT_DIR, DATA_DIR

DIR = ARTIFACT_DIR / "learn"
SNAP = DIR / "snapshots"
BRIEFS = DIR / "briefs"
ET = "America/New_York"
FLAGS = ["is_earnings", "days_to_earn", "news_on_count", "news_on_wsent", "gap_pre"]
DEFAULT_POLICY = dict(drop_features=[], train_sessions=None, sector_neutral=False, skip_events=False,
                      version=0, changed_at=None, why="starting model")
HOLDOUT, PURGE = 60, 10


# ------------------------------------------------------------------------------------------ policy
_policy_cache: dict | None = None


def policy() -> dict:
    """The corrections the live model applies (written only by `weekly` after a held-out win)."""
    global _policy_cache
    if _policy_cache is None:
        p = DIR / "policy.json"
        pol = json.loads(p.read_text()) if p.exists() else {}
        from . import horizon
        if horizon.active() and pol.get("model") != horizon.VERSION:
            pol = {}                                     # a correction proven on another model says nothing about this one
        _policy_cache = {**DEFAULT_POLICY, **pol}
    return _policy_cache


_sectors: pd.Series | None = None


def sector_of(tickers) -> np.ndarray:
    global _sectors
    if _sectors is None:
        f = DATA_DIR / "tickers.parquet"
        _sectors = pd.read_parquet(f).set_index("ticker")["sector"] if f.exists() else pd.Series(dtype=str)
    return _sectors.reindex(tickers).fillna("Other").values


def adjust(df: pd.DataFrame, mu: np.ndarray, pol: dict | None = None) -> np.ndarray:
    """Apply the policy's corrections to raw scores (used by the live model and the backtest alike)."""
    pol = pol or policy()
    mu = np.asarray(mu, dtype=float).copy()
    if pol.get("skip_events"):
        ev = np.zeros(len(df), bool)
        if "is_earnings" in df:
            ev |= df["is_earnings"].fillna(0).values == 1
        if "news_on_count" in df:
            ev |= df["news_on_count"].fillna(0).values >= 3
        mu[ev] = 0.0                                     # neutral: never among the picks
    if pol.get("sector_neutral"):
        key = pd.MultiIndex.from_arrays([df.index.get_level_values("date"), sector_of(df.index.get_level_values("ticker"))])
        s = pd.Series(mu, index=key)
        mu = (s - s.groupby(level=[0, 1]).transform("mean")).values
    return mu


# ------------------------------------------------------------------------------------------ freeze
def freeze(today: pd.DataFrame, preds: pd.DataFrame, features: list[str], liquid: pd.Series, scan_date, made_at) -> bool:
    """Save every scored stock's view for the session. Only before the 09:30 open: a scan made later is
    not a prediction (and must never overwrite one)."""
    day = pd.Timestamp(scan_date)
    if pd.Timestamp(made_at) >= pd.Timestamp(f"{day.date()} 09:30", tz=ET):
        return False
    SNAP.mkdir(parents=True, exist_ok=True)
    cols = [c for c in dict.fromkeys(features + FLAGS) if c in today]
    s = today[cols].astype(np.float32).join(preds[[c for c in ("mu", "mu5", "p_cal") if c in preds]])
    s["liquid"] = liquid.reindex(s.index).fillna(False).values
    s = s.reset_index(level="date", drop=True)
    s.attrs = {}
    s.assign(made_at=str(made_at)).to_parquet(SNAP / f"{day.date()}.parquet")
    return True


def keep_brief(brief: dict) -> None:
    """A dated copy of the picks as issued (the first one made before the open wins)."""
    BRIEFS.mkdir(parents=True, exist_ok=True)
    f = BRIEFS / f"{brief['scan_date']}.json"
    made, opens = pd.Timestamp(brief["made_at"]), pd.Timestamp(f"{brief['scan_date']} 09:30", tz=ET)
    if f.exists():
        old = json.loads(f.read_text())
        if pd.Timestamp(old["made_at"]) < opens <= made:
            return                                       # never replace a pre-open record with a later scan
    f.write_text(json.dumps({k: brief.get(k) for k in ("scan_date", "made_at", "longs", "shorts", "week", "universe")}))


# ------------------------------------------------------------------------------------------ daily
def _prices() -> pd.DataFrame:
    p = pd.read_parquet(DATA_DIR / "prices.parquet", columns=["date", "ticker", "open", "close"])
    p["date"] = pd.to_datetime(p["date"])
    return p


def _betas(px: pd.DataFrame, day: pd.Timestamp, uni: list[str]) -> pd.Series:
    """60-session beta of each stock to the average tradable stock, from closes before `day`."""
    c = px[(px["date"] < day) & (px["date"] >= day - pd.Timedelta(days=120))].pivot(index="date", columns="ticker", values="close")
    r = np.log(c).diff().iloc[-60:]
    m = r[[t for t in uni if t in r]].mean(axis=1)
    return (r.apply(lambda s: s.cov(m)) / m.var()).clip(-1, 4)


def _cause(rel, mkt_part, sec_part, news, earn) -> str:
    if earn:
        return "earnings report"
    if news:
        return "news during the session"
    if abs(sec_part) >= 0.5 * abs(rel) and np.sign(sec_part) == np.sign(rel):
        return "its sector moved"
    if abs(mkt_part) >= 0.5 * abs(rel) and np.sign(mkt_part) == np.sign(rel):
        return "market sensitivity (beta)"
    return "stock-specific, no news found"


def postmortem(day: str, px: pd.DataFrame, news: pd.DataFrame) -> tuple[dict, list[dict], list[dict]] | None:
    d = pd.Timestamp(day)
    today = px[px["date"] == d].dropna().set_index("ticker")
    bf = BRIEFS / f"{day}.json"
    if today.empty or not bf.exists():
        return None
    brief = json.loads(bf.read_text())
    move = today["close"] / today["open"] - 1
    snap_f = SNAP / f"{day}.parquet"
    snap = pd.read_parquet(snap_f) if snap_f.exists() else None
    uni = [t for t in (brief.get("universe") or []) if t in move.index] or \
          ([t for t in snap.index[snap["liquid"]] if t in move.index] if snap is not None else list(move.index))
    mkt = float(move.reindex(uni).mean())
    rel = move - mkt
    beta = _betas(px, d, uni)
    sec = pd.Series(sector_of(rel.index), index=rel.index)
    sec_rel = rel.reindex(uni).groupby(sec.reindex(uni)).mean()
    made = pd.Timestamp(brief["made_at"])
    close_t = pd.Timestamp(f"{day} 16:00", tz=ET)
    fresh = news[(news["published_at"] > made) & (news["published_at"] <= close_t)]
    fresh_n = fresh.groupby("ticker").size()
    fair = made < pd.Timestamp(f"{day} 09:30", tz=ET)
    picks = []
    for i in (brief.get("longs") or []) + (brief.get("shorts") or []):
        t = i["ticker"]
        if t not in move.index:
            continue
        sgn = 1 if i["action"] == "BUY" else -1
        r = float(rel[t])
        b = float(beta.get(t, 1.0)) if pd.notna(beta.get(t, np.nan)) else 1.0
        mkt_part = (b - 1) * mkt
        sec_part = float(sec_rel.get(sec[t], 0.0))
        earn = bool(i.get("earnings_today")) or (snap is not None and t in snap.index and snap.at[t, "is_earnings"] == 1)
        n_news = int(fresh_n.get(t, 0))
        ok = r * sgn > 0
        top = fresh[fresh["ticker"] == t].sort_values("published_at").head(2)["headline"].tolist()
        picks.append(dict(date=day, ticker=t, action=i["action"], sector=sec[t], move=float(move[t]), rel=r, correct=bool(ok),
                          beta=round(b, 2), market_part=mkt_part, sector_part=sec_part, news_after=n_news, earnings=earn,
                          cause=None if ok else _cause(r * sgn, mkt_part * sgn, sec_part * sgn, n_news > 0, earn),
                          headlines=top, why=[w.get("label") for w in (i.get("why") or [])[:3]]))
    rows = pd.DataFrame(picks)
    longs, shorts = rows[rows.action == "BUY"], rows[rows.action == "SHORT"]
    day_row = dict(date=day, fair=fair, made_at=brief["made_at"], picks=len(rows), right=int(rows["correct"].sum()) if len(rows) else 0,
                   book=float((longs["move"].mean() - shorts["move"].mean()) / 2) if len(longs) and len(shorts) else None,
                   market=mkt, spy=float(move["SPY"]) if "SPY" in move.index else None)
    fic = []
    if snap is not None:
        s = snap[snap.index.isin(uni)].join(rel.rename("rel"), how="inner")
        day_row["ic_all"] = float(s["mu"].corr(s["rel"], method="spearman"))
        day_row["scored"] = int(len(s))
        q = s["mu"].rank(pct=True)
        day_row["decile_spread"] = float(s.loc[q > 0.9, "rel"].mean() - s.loc[q <= 0.1, "rel"].mean())
        skip = {"mu", "mu5", "p_cal", "liquid", "made_at", "rel"}
        for c in s.columns:
            if c not in skip and s[c].nunique() > 5:
                fic.append(dict(date=day, feature=c, ic=float(s[c].corr(s["rel"], method="spearman"))))
    return day_row, picks, fic


def _append(name: str, rows: list[dict], key: list[str]) -> pd.DataFrame:
    f = DIR / name
    new = pd.DataFrame(rows)
    df = pd.concat([pd.read_parquet(f), new], ignore_index=True) if f.exists() else new
    if len(df):
        df = df.drop_duplicates(key, keep="last").sort_values(key)
        df.to_parquet(f, index=False)
    return df


def daily() -> list[str]:
    """Grade every recorded session that has closed and is not graded yet (re-grades the last 3)."""
    DIR.mkdir(parents=True, exist_ok=True)
    px = _prices()
    last = px["date"].max()
    news = pd.read_parquet(DATA_DIR / "news.parquet", columns=["published_at", "ticker", "headline"])
    news["published_at"] = pd.to_datetime(news["published_at"], utc=True).dt.tz_convert(ET)
    graded = set(pd.read_parquet(DIR / "days.parquet")["date"]) if (DIR / "days.parquet").exists() else set()
    days = sorted(f.stem for f in BRIEFS.glob("*.json"))
    todo = [d for d in days if pd.Timestamp(d) <= last and (d not in graded or d in days[-3:])]
    D, P, F = [], [], []
    for d in todo:
        out = postmortem(d, px, news)
        if out:
            D.append(out[0]); P += out[1]; F += out[2]
    if D:
        _append("days.parquet", D, ["date"])
        _append("picks.parquet", [{**p, "headlines": json.dumps(p["headlines"]), "why": json.dumps(p["why"])} for p in P],
                ["date", "ticker", "action"])
    if F:
        _append("feature_ic.parquet", F, ["date", "feature"])
    report()
    return [x["date"] for x in D]


# ------------------------------------------------------------------------------------------ weekly
def _daily_ic(panel: pd.DataFrame, col: str, tgt: str) -> pd.Series:
    d = panel[[col, tgt]].dropna()
    return d.groupby(level="date").apply(lambda g: g[col].corr(g[tgt], method="spearman") if len(g) > 30 else np.nan).dropna()


def _t(s: pd.Series) -> float:
    return float(s.mean() / s.std() * np.sqrt(len(s))) if len(s) > 2 and s.std() > 0 else 0.0


def weekly(max_train: int = 1_500_000) -> dict:
    """Diagnose, then test corrections on the last HOLDOUT sessions; promote only a clear, two-half win."""
    import lightgbm as lgb

    from .config import SETTINGS
    from .data.loader import load_all
    from .features import build_panel, feature_columns
    from .research import PARAMS, evaluate
    from .universe import liquid_mask

    DIR.mkdir(parents=True, exist_ok=True)
    tables, _ = load_all()
    panel = build_panel(tables)
    tgt = SETTINGS.model.target if SETTINGS.model.target in panel else "z_x"
    pol = policy()
    feats_all = feature_columns(panel)
    feats = [f for f in feats_all if f not in set(pol["drop_features"])]
    day = panel.index.get_level_values("date")
    dates = day.unique().sort_values()
    liq = liquid_mask(panel).values
    panel["rel_oc"] = panel["r_oc"] - panel.loc[liq, "r_oc"].groupby(level="date").mean().reindex(day).values
    L = panel[liq]

    # ---- 1. which signals stopped working: each feature's daily rank IC, last 60 sessions vs all history
    recent = dates[-HOLDOUT:]
    decay = []
    for f in feats_all:
        ic = _daily_ic(L, f, tgt)
        if len(ic) < 200:
            continue
        r, h = ic[ic.index.isin(recent)], ic[~ic.index.isin(recent)]
        state = ("flipped" if np.sign(r.mean()) != np.sign(h.mean()) and abs(_t(r)) > 2 and abs(_t(h)) > 2
                 else "weaker" if abs(_t(h)) > 2 and abs(r.mean()) < 0.3 * abs(h.mean())
                 else "no signal" if abs(_t(h)) < 1 else "holding")
        decay.append(dict(feature=f, ic_history=float(h.mean()), t_history=_t(h), ic_recent=float(r.mean()),
                          t_recent=_t(r), state=state))
    decay.sort(key=lambda x: -abs(x["ic_history"]))
    flipped = [x["feature"] for x in decay if x["state"] == "flipped"]

    # ---- 2. where the live model is wrong: its out-of-sample scores, last 120 sessions, by segment
    segments = []
    oos_f = ARTIFACT_DIR / "oos_predictions.parquet"
    if oos_f.exists():
        oos = pd.read_parquet(oos_f, columns=["mu"])
        o = L.join(oos, how="inner")
        o = o[o.index.get_level_values("date").isin(dates[-120:])]
        if len(o):
            o = o.assign(sector=sector_of(o.index.get_level_values("ticker")),
                         event=np.where(o["is_earnings"] == 1, "earnings day", np.where(o["news_on_count"].fillna(0) >= 3, "heavy news", "quiet")),
                         beta=pd.qcut(o["beta_60"].rank(method="first"), 3, labels=["low beta", "mid beta", "high beta"]))
            for by in ("sector", "event", "beta"):
                for k, g in o.groupby(by, observed=True):
                    ic = _daily_ic(g, "mu", "rel_oc")
                    if len(ic) >= 20:
                        segments.append(dict(by=by, segment=str(k), ic=float(ic.mean()), t=_t(ic), days=len(ic), rows=int(len(g))))

    # ---- 3. corrections, each tested on the held-out sessions (training stops PURGE sessions before)
    cut, start = dates[-HOLDOUT - PURGE], dates[-HOLDOUT]
    train = panel[(day < cut) & panel[tgt].notna()]
    test = L[L.index.get_level_values("date") >= start]
    halves = test.index.get_level_values("date") < recent[HOLDOUT // 2]

    def fit(cols, rows=None):
        tr = train if rows is None else train[train.index.get_level_values("date") >= dates[max(0, len(dates) - HOLDOUT - PURGE - rows)]]
        tr = tr.iloc[-max_train:]
        m = lgb.LGBMRegressor(**PARAMS).fit(tr[cols].astype(np.float32), tr[tgt])
        return m.predict(test[cols].astype(np.float32))

    def score(name, change, p, newpol, note):
        p = pd.Series(adjust(test, p, newpol), index=test.index)
        full = evaluate(test, p.values, 1, k=10)
        a, b = evaluate(test[halves], p[halves].values, 1, k=10), evaluate(test[~halves], p[~halves].values, 1, k=10)
        return dict(name=name, change=change, note=note, policy=newpol, ic=full["ic"], ic_t=full["ic_t"],
                    net_bps_day=full["net_bps_day"], hit_long=full["hit_long"], hit_short=full["hit_short"],
                    half1_bps=a["net_bps_day"], half2_bps=b["net_bps_day"])

    from . import horizon
    new = horizon.lookup(test.index)                     # the live ranking scores, each from a model that never saw that year
    base_p = fit(feats, pol["train_sessions"]) if new is None else new["mu"].fillna(0.0).values
    if new is not None:
        flipped = []                                     # its signals are retrained as a set, not dropped one by one
        pol = {**pol, "model": horizon.VERSION}
    tried = [score("current model", None, base_p, pol, "what runs live now")]
    if flipped:
        tried.append(score("drop signals that flipped", "drop_features", fit([f for f in feats if f not in flipped], pol["train_sessions"]),
                           {**pol, "drop_features": sorted(set(pol["drop_features"]) | set(flipped))}, ", ".join(flipped)))
    if new is None and not pol["train_sessions"]:
        tried.append(score("train on the last 2 years only", "train_sessions", fit(feats, 504), {**pol, "train_sessions": 504},
                           "markets change; older years may teach the wrong lessons"))
    tried.append(score("toggle: compare within sector", "sector_neutral", base_p, {**pol, "sector_neutral": not pol["sector_neutral"]},
                       "rank each stock against its own sector, so a sector-wide move cannot sink a pick"))
    tried.append(score("toggle: skip earnings / heavy-news stocks", "skip_events", base_p, {**pol, "skip_events": not pol["skip_events"]},
                       "the model cannot see the report or the story before it lands"))

    champ = tried[0]
    wins = [c for c in tried[1:] if c["net_bps_day"] > champ["net_bps_day"] + 1.0 and c["ic"] > champ["ic"]
            and c["half1_bps"] > champ["half1_bps"] and c["half2_bps"] > champ["half2_bps"]]
    decision = dict(promoted=None, reason="no correction beat the current model in both halves of the held-out period; nothing changed")
    if wins:
        best = max(wins, key=lambda c: c["net_bps_day"])
        new = {**best["policy"], "version": pol["version"] + 1, "changed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "why": f"{best['name']}: {best['net_bps_day']:+.1f} vs {champ['net_bps_day']:+.1f} bp/day held out"}
        (DIR / "policy.json").write_text(json.dumps(new, indent=1))
        decision = dict(promoted=best["name"], reason=new["why"] + "; live from the next scan")
    hist_f = DIR / "weekly_history.json"
    hist = json.loads(hist_f.read_text()) if hist_f.exists() else []
    hist.append(dict(at=datetime.now(timezone.utc).isoformat(timespec="seconds"), holdout=[str(start.date()), str(dates[-1].date())],
                     tried=[{k: v for k, v in c.items() if k != "policy"} for c in tried], decision=decision))
    hist_f.write_text(json.dumps(_clean(hist[-52:]), indent=1))
    out = dict(at=hist[-1]["at"], holdout=hist[-1]["holdout"], features=decay, segments=segments, tried=hist[-1]["tried"],
               decision=decision, trials_total=sum(len(h["tried"]) - 1 for h in hist))
    (DIR / "weekly.json").write_text(json.dumps(_clean(out), indent=1))
    report()
    return out


# ------------------------------------------------------------------------------------------ report
def _clean(o):
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.bool_, bool)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return None if not np.isfinite(o) else float(o)
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.isoformat()
    return o


def report() -> dict:
    """artifacts/learn/report.json for the Learning page."""
    days = pd.read_parquet(DIR / "days.parquet") if (DIR / "days.parquet").exists() else pd.DataFrame()
    picks = pd.read_parquet(DIR / "picks.parquet") if (DIR / "picks.parquet").exists() else pd.DataFrame()
    fic = pd.read_parquet(DIR / "feature_ic.parquet") if (DIR / "feature_ic.parquet").exists() else pd.DataFrame()
    weekly_ = json.loads((DIR / "weekly.json").read_text()) if (DIR / "weekly.json").exists() else None
    causes = []
    if len(picks):
        miss = picks[~picks["correct"]]
        causes = [dict(cause=k, n=int(v), share=float(v / len(miss))) for k, v in miss["cause"].value_counts().items()]
        picks = picks.assign(headlines=picks["headlines"].map(json.loads), why=picks["why"].map(json.loads))
    live_ic = []
    if len(fic):
        g = fic.groupby("feature")["ic"]
        live_ic = (pd.DataFrame(dict(ic=g.mean(), days=g.size())).sort_values("ic").reset_index().to_dict("records"))
    out = dict(generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), policy=policy(),
               days=days.sort_values("date", ascending=False).to_dict("records") if len(days) else [],
               picks=picks.sort_values(["date", "rel"], ascending=[False, True]).to_dict("records") if len(picks) else [],
               causes=causes, live_feature_ic=live_ic, weekly=weekly_,
               totals=dict(days=int(len(days)), fair_days=int(days["fair"].sum()) if len(days) else 0,
                           picks=int(len(picks)), right=int(picks["correct"].sum()) if len(picks) else 0,
                           ic_all=float(days["ic_all"].mean()) if "ic_all" in days and days["ic_all"].notna().any() else None))
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "report.json").write_text(json.dumps(_clean(out)))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["daily", "weekly", "report"])
    a = ap.parse_args()
    print(json.dumps({"daily": daily, "weekly": weekly, "report": report}[a.cmd](), default=str)[:2000])
