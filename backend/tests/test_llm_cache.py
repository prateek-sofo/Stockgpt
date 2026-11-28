import pandas as pd

from stockgpt.nlp.sentiment import CachedScorer


class FakeClaude:
    model = "fake"
    def __init__(self): self.sent = []
    def score(self, hs):
        self.sent += hs
        return pd.DataFrame([(0.5, 0.5, "earnings")] * len(hs), columns=["sentiment", "magnitude", "event"])


def test_cache_sends_each_headline_once_and_caps(tmp_path):
    inner = FakeClaude()
    s = CachedScorer(inner, tmp_path / "c.parquet", max_new=2)
    out = s.score(["a", "b", "c", "a"])
    assert inner.sent == ["a", "b"]                 # capped at 2 new, duplicates sent once
    assert list(out["sentiment"][:2]) == [0.5, 0.5] and len(out) == 4
    s.score(["a", "b", "c"])
    assert inner.sent == ["a", "b", "c"]            # only the uncached one goes out next run


class PricedClaude(FakeClaude):
    def __init__(self): super().__init__(); self.budget_usd = float("inf"); self.spent_usd = 0.0
    def score(self, hs):
        self.spent_usd += 60.0                       # each run "costs" $60
        return super().score(hs)


def test_monthly_cap_stops_claude(tmp_path):
    inner = PricedClaude()
    s = CachedScorer(inner, tmp_path / "c.parquet", max_new=10, monthly_usd=100)
    s.score(["a"]); s.score(["b"])                  # $120 spent: over the cap
    s.score(["c"])
    assert inner.sent == ["a", "b"]                 # third run uses the lexicon, sends nothing
