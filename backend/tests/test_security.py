"""The limits that apply when the address is public: who may refresh, which symbols are served, how
many requests an address gets, which headers every answer carries."""
import json

import pytest
from fastapi.testclient import TestClient

from stockgpt import api, security
from stockgpt.sources import street


@pytest.fixture
def site(tmp_path, monkeypatch):
    """An artifacts folder with two known tickers, and an API that cannot reach another site."""
    (tmp_path / "tickers").mkdir()
    (tmp_path / "tickers" / "AAA.json").write_text(json.dumps({"ticker": "AAA"}))
    (tmp_path / "all.json").write_text(json.dumps({"cols": ["ticker"], "rows": [["AAA"], ["BRK.B"]], "as_of": "2026-12-14"}))
    (tmp_path / "secret.txt").write_text("outside the served names")
    for mod in (api, security):
        monkeypatch.setattr(mod, "ARTIFACT_DIR", tmp_path)
    monkeypatch.setattr(api, "_ART", tmp_path.resolve())
    monkeypatch.setattr(security, "_symbols", (0.0, frozenset()))
    monkeypatch.setattr(street, "DIR", tmp_path / "street")
    monkeypatch.setattr(api, "_all", security.RateLimiter(1000))
    monkeypatch.setattr(api, "_live", security.RateLimiter(1000))
    calls = []
    monkeypatch.setattr(street, "fetch", lambda s: calls.append(s) or dict(ticker=s, analysts={"n": 1}, fetched_at="now"))
    monkeypatch.setattr(api.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: None})())
    monkeypatch.setattr(api, "_job", {"running": False, "log": "secret build output", "mode": None})
    return TestClient(api.app), calls


def cfg(monkeypatch, **kw):
    monkeypatch.setattr(api, "CFG", security.Settings(**kw))


def test_refresh_is_off_for_visitors(site, monkeypatch):
    c, _ = site
    hdr = {"X-StockGPT": "refresh"}
    cfg(monkeypatch)                                              # default: off
    assert c.post("/api/run", headers=hdr).status_code == 403
    assert c.post("/api/run", headers={**hdr, "X-Forwarded-Email": "a@b.co"}).status_code == 403
    status = c.get("/api/run").json()
    assert status["allowed"] is False and status["log"] == ""     # build output is not shown to visitors

    cfg(monkeypatch, refresh="signed-in")
    assert c.post("/api/run", headers=hdr).status_code == 403
    assert c.post("/api/run", headers={**hdr, "X-Forwarded-Email": "anonymous"}).status_code == 403
    assert c.post("/api/run", headers={"X-Forwarded-Email": "a@b.co"}).status_code == 403      # no cross-site posts
    assert c.post("/api/run?mode=rm", headers={**hdr, "X-Forwarded-Email": "a@b.co"}).status_code == 400
    assert c.post("/api/run", headers={**hdr, "X-Forwarded-Email": "a@b.co"}).json()["started"] is True
    assert c.post("/api/run", headers={**hdr, "X-Forwarded-Email": "a@b.co"}).json()["started"] is False   # one at a time
    assert c.get("/api/run", headers={"X-Forwarded-Email": "a@b.co"}).json()["allowed"] is True


def test_refresh_token(site, monkeypatch):
    c, _ = site
    cfg(monkeypatch, refresh_token="s3cret-token")
    hdr = {"X-StockGPT": "refresh"}
    assert c.post("/api/run", headers={**hdr, "X-StockGPT-Token": "wrong"}).status_code == 403
    assert c.post("/api/run", headers={**hdr, "X-StockGPT-Token": "s3cret-token"}).json()["started"] is True


@pytest.mark.parametrize("path", ["/api/ticker/%2e%2e", "/api/ticker/%2e%2e%2fsecret", "/api/ticker/..%2F..%2Fetc%2Fpasswd",
                                  "/api/stock/ZZZZ", "/api/ticker/secret.txt", "/api/light/%2e%2e", "/api/journal/2026-13-99", "/api",
                                  "/api/live/options/ZZZZ", "/api/nothing-here"])
def test_only_known_names_are_served(site, path):
    c, calls = site
    r = c.get(path)
    assert r.status_code in (400, 404) and "outside" not in r.text
    assert calls == []                                            # an unknown symbol never causes a call to another site


def test_known_symbol_is_served_and_fetched_once(site):
    c, calls = site
    assert c.get("/api/ticker/aaa").json() == {"ticker": "AAA"}
    assert c.get("/api/stock/AAA").json()["analysts"]["data"] == {"n": 1}
    assert c.get("/api/stock/AAA").status_code == 200
    assert calls == ["AAA"]                                       # the second answer came from the stored copy


def test_outbound_budget_falls_back_to_stored_data(site, monkeypatch):
    c, calls = site
    monkeypatch.setattr(api, "_out", security.Outbound(per_min=1, parallel=1))
    assert c.get("/api/stock/AAA").status_code == 200 and calls == ["AAA"]
    r = c.get("/api/stock/BRK.B")                                 # budget spent: answered without a fetch
    assert r.status_code == 200 and calls == ["AAA"] and r.json()["analysts"]["data"] is None


def test_quotes_are_capped_and_filtered(site, monkeypatch):
    c, _ = site
    seen = []
    monkeypatch.setattr(api.live, "quotes", lambda syms: seen.append(syms) or {})
    c.get("/api/live/quotes?symbols=AAA,ZZZZ,^GSPC,SPY,AAA," + ",".join(f"X{i}" for i in range(50)))
    assert seen == [["AAA", "SPY"]]
    assert c.get("/api/live/quotes?symbols=" + "A," * 300).status_code == 400


def test_rate_limit_per_address(site, monkeypatch):
    c, _ = site
    monkeypatch.setattr(api, "_all", security.RateLimiter(3))
    codes = [c.get("/api/ticker/AAA").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    r = c.get("/api/ticker/AAA")
    assert int(r.headers["retry-after"]) >= 1 and r.headers["cache-control"] == "no-store"
    # another visitor behind the same proxy is counted on their own address
    assert c.get("/api/ticker/AAA", headers={"X-Forwarded-For": "6.6.6.6, 203.0.113.9"}).status_code == 200


def test_rate_limiter_window_and_memory():
    rl = security.RateLimiter(2, window=60, max_keys=100)
    assert [rl.allow("a", now=t)[0] for t in (0, 1, 2, 61)] == [True, True, False, True]
    for i in range(1000):
        rl.allow(f"k{i}", now=100)
    assert len(rl._hits) <= 100


def test_client_ip_trusts_only_the_local_proxy():
    assert security.client_ip("127.0.0.1", "1.1.1.1, 203.0.113.9") == "203.0.113.9"   # the entry the proxy appended
    assert security.client_ip("198.51.100.7", "203.0.113.9") == "198.51.100.7"        # direct caller cannot pose as another
    assert security.client_ip("127.0.0.1", "<script>") == "127.0.0.1"


def test_headers_and_closed_defaults(site):
    c, _ = site
    r = c.get("/api/ticker/AAA", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers          # other sites cannot read the API from a browser
    assert "script-src 'self'" in r.headers["content-security-policy"] and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "public, max-age=60"
    assert "swagger" not in c.get("/docs").text.lower()            # the interactive docs are off by default
    assert '"openapi"' not in c.get("/openapi.json").text and '"paths"' not in c.get("/openapi.json").text
    assert c.request("DELETE", "/api/ticker/AAA").status_code == 405
    assert c.get("/api/ticker/AAA?x=" + "a" * 3000).status_code == 413


def test_symbol_shape():
    assert security.clean_symbol("brk.b") == "BRK.B" and security.clean_symbol("BF-B") == "BF-B"
    for bad in ("", "..", ".A", "-A", "A/B", "A B", "A" * 11, "A%00", "../x"):
        assert security.clean_symbol(bad) is None
