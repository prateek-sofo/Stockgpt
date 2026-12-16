"""HTTP API + static UI.

    uvicorn stockgpt.api:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import live, security
from .config import ARTIFACT_DIR, ROOT

CFG = security.settings()
# Visitors only read. The interactive API docs are off unless STOCKGPT_DOCS=1.
app = FastAPI(title="StockGPT", version="0.1.0", docs_url="/docs" if CFG.docs else None, redoc_url=None,
              openapi_url="/openapi.json" if CFG.docs else None)
if CFG.cors_origins:        # same origin needs no CORS; other origins only when named, and only to read
    app.add_middleware(CORSMiddleware, allow_origins=list(CFG.cors_origins), allow_methods=["GET"], allow_headers=[])
if CFG.allowed_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(CFG.allowed_hosts))

_all = security.RateLimiter(CFG.rate_per_min)
_live = security.RateLimiter(CFG.live_per_min)
_out = security.Outbound(CFG.outbound_per_min, CFG.outbound_parallel)
live.budget = _out          # live quotes spend from the same budget as every other call to another site
OUTBOUND = ("/api/live/", "/api/stock/")     # paths that can make this server call another site
MAX_URL = 2048


@app.middleware("http")
async def guard(request: Request, call_next):
    """Every request: method and size checks, a per-address rate limit, then the security headers."""
    path = request.url.path
    if request.method not in ("GET", "HEAD", "POST", "OPTIONS"):
        resp = JSONResponse({"detail": "method not allowed"}, 405)
    elif len(str(request.url)) > MAX_URL or int(request.headers.get("content-length") or 0) > 1024:
        resp = JSONResponse({"detail": "request too large"}, 413)
    else:
        ip = security.client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))
        ok, wait = _all.allow(ip)
        if ok and path.startswith(OUTBOUND):
            ok, wait = _live.allow(ip)
        if ok:
            resp = await call_next(request)
        else:
            resp = JSONResponse({"detail": "too many requests; try again shortly"}, 429, {"Retry-After": str(wait)})
    for k, v in security.HEADERS.items():
        resp.headers.setdefault(k, v)
    if resp.status_code == 200:
        resp.headers.setdefault("Cache-Control", security.cache_control(path))
    else:
        resp.headers["Cache-Control"] = "no-store"
    return resp


_job = {"running": False, "log": "", "mode": None}
_job_lock = threading.Lock()
_ART = ARTIFACT_DIR.resolve()


def _load(name: str):
    """A built file from the artifacts folder. The name never comes from a visitor unchecked, and the
    resolved path must still be inside the folder."""
    p = (ARTIFACT_DIR / name).resolve()
    if _ART not in p.parents or not p.is_file():
        raise HTTPException(404, "not available yet")
    return json.loads(p.read_text())


def _symbol(raw: str) -> str:
    """A ticker the pipeline has on file; anything else is refused before it reaches the disk or another site."""
    s = security.clean_symbol(raw)
    if s is None:
        raise HTTPException(400, "bad symbol")
    if s not in security.known_symbols():
        raise HTTPException(404, "unknown symbol")
    return s


@app.get("/api/health")
def health():
    return {"ok": True, "artifacts": (ARTIFACT_DIR / "meta.json").exists()}


@app.get("/api/meta")
def meta():
    return _load("meta.json")


@app.get("/api/brief")
def brief():
    return _load("brief.json")


@app.get("/api/backtest")
def backtest():
    return _load("backtest.json")


@app.get("/api/ablation")
def ablation():
    return _load("ablation.json")


@app.get("/api/accuracy")
def accuracy():
    return _load("accuracy.json")


@app.get("/api/research")
def research():
    return _load("research.json")


@app.get("/api/universe")
def universe():
    return _load("universe.json")


@app.get("/api/longterm")
def longterm():
    return _load("longterm.json")


@app.get("/api/ticker/{symbol}")
def ticker(symbol: str):
    return _load(f"tickers/{_symbol(symbol)}.json")


@app.get("/api/picks")
def picks():
    """High-confidence picks for the week and for three months, with the record behind them (stockgpt.picks)."""
    return _load("picks.json")


@app.get("/api/trades")
def trades():
    """Trade tickets for each way of trading, with the tested record behind each rule (stockgpt.trades), and
    for each idea the strong signals on file (insider buying, analyst changes, big holders, news)."""
    from . import signals
    out = _load("trades.json")
    for s in out.get("strategies", []):
        for c in s.get("ideas", []) + s.get("watch", []):
            c["signals"] = signals.for_symbol(c["ticker"], top=3)
    return out


@app.get("/api/plans")
def plans():
    """Every tradable stock against every time frame: trade, watch or no trade."""
    return _load("plans/index.json")


@app.get("/api/plan/{symbol}")
def plan(symbol: str):
    """One stock's ticket for every time frame, and the strong signals on file for it."""
    from . import signals
    sym = _symbol(symbol)
    row = _load(f"plans/{sym[0] if sym[0].isalpha() else '0'}.json").get(sym)
    if row is None:
        raise HTTPException(404, "not found")
    return dict(row, signals=signals.for_symbol(sym), signals_checked=signals.checked(sym))


_paper_busy = threading.Lock()


@app.get("/api/paper")
def paper_account():
    """The forward test: a paper account that follows the tickets. Reading it never waits on another site; when
    the marks are older than ten minutes one refresh is started in the background, within the outbound budget."""
    from . import paper

    def refresh():
        try:
            with _out.slot() as ok:
                if ok:
                    paper.step()
        finally:
            _paper_busy.release()

    if paper.load() is not None and paper.stale() and _paper_busy.acquire(blocking=False):
        threading.Thread(target=refresh, daemon=True).start()
    return paper.view()


@app.get("/api/stock/{symbol}")
def stock(symbol: str):
    """The stock page in one answer: recommendation, reasons, risks, analysts, insiders, big holders."""
    from . import stockview
    from .sources import street
    sym = _symbol(symbol)
    if street.fresh(sym):                       # stored copy is current: no call to another site
        return stockview.compose(sym, offline=True)
    with _out.slot() as ok:                     # budget spent: show what is on file, with its own date
        return stockview.compose(sym, offline=not ok)


@app.get("/api/market")
def market():
    return _load("market.json")


@app.get("/api/all")
def all_tickers():
    return _load("all.json")


@app.get("/api/light/{shard}")
def light(shard: str):
    if not re.fullmatch(r"[A-Z0]", shard):
        raise HTTPException(400, "bad shard")
    return _load(f"light/{shard}.json")


@app.get("/api/journal")
def journal_index():
    return _load("journal.json")


@app.get("/api/journal/{day}")
def journal_day(day: str):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise HTTPException(400, "bad date")
    return _load(f"journal/{day}.json")


@app.get("/api/gaptrade")
def gap_trade():
    """The opening-gap day trade, on paper only (stockgpt.gaptrade)."""
    return _load("gaptrade.json")


@app.get("/api/learn")
def learn_report():
    """The learning loop: graded picks, causes of misses, signal decay, corrections tested (stockgpt.learn)."""
    return _load("learn/report.json")


@app.get("/api/intraday")
def intraday_feed():
    """The two-minute loop's alerts and its scorecard (python -m stockgpt.intraday loop)."""
    return _load("intraday.json")


DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
INDEXES = {"SPY", "QQQ", "IWM", "DIA"}       # quoted for context even where the pipeline keeps no page for them
MAX_QUOTES = 25


@app.get("/api/live/board")
def live_board():
    """Today's ideas against live prices, with a live option quote for each."""
    return live.board(_load("brief.json"))


@app.get("/api/live/option")
def live_option(symbol: str, action: str = "BUY", expiry: str | None = None, strike: float | None = None):
    """Live quote for the contract that expresses an idea: the suggested strike, or at the money."""
    sym = _symbol(symbol)
    if (expiry and not DATE.fullmatch(expiry)) or (strike is not None and not 0 < strike < 1e6) or action.upper() not in ("BUY", "SHORT", "SELL"):
        raise HTTPException(400, "bad request")
    exp = expiry or _load("brief.json").get("option_expiry") or ""
    q = live.option_quote(sym, exp, strike, "C" if action.upper() == "BUY" else "P")
    if q is None:
        raise HTTPException(404, "no live option quote right now")
    return q


@app.get("/api/live/quotes")
def live_quotes(symbols: str):
    if len(symbols) > 400:
        raise HTTPException(400, "too many symbols")
    known = security.known_symbols()
    syms = [s for s in dict.fromkeys(x.strip() for x in symbols.upper().split(",")) if s in known or s in INDEXES]
    return live.quotes(syms[:MAX_QUOTES])


@app.get("/api/live/options/{symbol}")
def live_options(symbol: str, expiry: str | None = None):
    sym = _symbol(symbol)
    if expiry and not DATE.fullmatch(expiry):
        raise HTTPException(400, "bad request")
    ch = live.option_chain(sym, expiry)
    if ch is None:
        raise HTTPException(404, "no listed options found")
    return ch


REFRESH_CMD = Path("/srv/stockgpt/current/infra/aws/daily.sh")     # on the server: the full data refresh + scan


def _may_refresh(request: Request) -> bool:
    return security.may_refresh(CFG, request.headers.get("x-forwarded-email"), request.headers.get("x-stockgpt-token"))


@app.post("/api/run")
def run(request: Request, mode: str = "scan"):
    """Refresh button: pull the latest prices and Sofo World news, refit the model and rescan.
    On the server this runs infra/aws/daily.sh scan (the same job as the timers; a lock stops two at once).
    After the 4 pm close the scan is for the next session.

    Not for visitors: allowed only as STOCKGPT_REFRESH says (off by default; see security.may_refresh).
    The X-StockGPT header is still required, so a form on another site cannot start one for a signed-in user."""
    if request.headers.get("x-stockgpt") != "refresh" or not _may_refresh(request):
        raise HTTPException(403, "refresh is not available")
    if mode not in ("scan", "full"):
        raise HTTPException(400, "bad mode")
    with _job_lock:                              # two clicks at once start one job
        if _job["running"]:
            return {"started": False, "reason": "already running"}
        _job.update(running=True, log="", mode=mode, started_at=_now(), finished_at=None, ok=None)
    if REFRESH_CMD.exists():
        args = [str(REFRESH_CMD), "scan"]
    else:
        args = [sys.executable, "-m", "stockgpt.pipeline"] + (["--scan"] if mode == "scan" else [])

    def work():
        rc = 1
        try:
            proc = subprocess.Popen(args, cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
            for line in proc.stdout:
                _job["log"] = (_job["log"] + line)[-4000:]
            rc = proc.wait()
        finally:
            _job.update(running=False, finished_at=_now(), ok=rc == 0,
                        log=_job["log"] + ("" if rc != 75 else "\nanother refresh was already running"))

    threading.Thread(target=work, daemon=True).start()
    return {"started": True, "mode": mode}


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@app.get("/api/run")
def run_status(request: Request):
    """Whether a refresh is running. The job's output goes only to those who may start one."""
    allowed = _may_refresh(request)
    out = {k: _job.get(k) for k in ("running", "mode", "started_at", "finished_at", "ok")}
    return dict(out, allowed=allowed, log=_job["log"] if allowed else "")


DIST = ROOT / "frontend" / "dist"
_DIST = DIST.resolve()
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"])
    def spa(path: str):
        if path == "api" or path.startswith("api/"):                  # an unknown API path is an error, not the page
            raise HTTPException(404, "not found")
        f = (DIST / path).resolve()
        if path and _DIST in f.parents and f.is_file():
            return FileResponse(f)
        return FileResponse(DIST / "index.html")
