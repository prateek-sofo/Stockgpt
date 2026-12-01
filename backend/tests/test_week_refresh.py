import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from stockgpt import api
from stockgpt.scanner import week_ahead


def test_week_ahead_ranks_by_5day_model():
    d = pd.Timestamp("2026-12-01")
    tks = [f"T{i}" for i in range(30)]
    idx = pd.MultiIndex.from_product([[d], tks], names=["date", "ticker"])
    liq = pd.DataFrame(dict(open_px=np.nan, prev_close=10.0, gap_pre=0.0, sig_d=0.02), index=idx)
    preds = pd.DataFrame(dict(mu5=np.linspace(-1, 1, 30)), index=idx)
    meta = pd.DataFrame(dict(name=tks, sector="X"), index=pd.Index(tks, name="ticker"))
    w = week_ahead(liq, liq.assign(r_fwd5=np.nan), preds, meta, d, lambda tk, n: [], n=5)
    assert w["buy_on"] == "2026-12-01" and w["sell_on"] == "2026-12-07"     # 5 sessions, over a weekend
    assert [i["ticker"] for i in w["longs"]][0] == "T29" and w["shorts"][0]["ticker"] == "T0"
    assert "outcome" not in w["longs"][0]


def test_refresh_needs_header(monkeypatch):
    c = TestClient(api.app)
    assert c.post("/api/run").status_code == 403
    monkeypatch.setattr(api.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: None})())
    assert c.post("/api/run", headers={"X-StockGPT": "refresh"}).json()["started"] is True


def test_liquid_mask_ignores_missing_option_data():
    from stockgpt.universe import liquid_mask
    idx = pd.MultiIndex.from_product([[pd.Timestamp("2026-11-30")], ["A", "B"]], names=["date", "ticker"])
    p = pd.DataFrame(dict(prev_close=50.0, log_adv20=9.0, log_opt_vol20=[np.nan, 1.0], atm_spread=[np.nan, 0.5]), index=idx)
    assert liquid_mask(p).tolist() == [True, False]
