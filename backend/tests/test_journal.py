"""The live record: every finished session is graded from the prices the picks were made from."""
import re

import pandas as pd
import pytest

from stockgpt import journal
from stockgpt.config import ROOT


@pytest.fixture
def record(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "DATA_DIR", tmp_path)
    monkeypatch.setattr(journal, "ARTIFACT_DIR", tmp_path)
    monkeypatch.setattr(journal, "DIR", tmp_path / "journal")
    monkeypatch.setattr(journal, "PUBLISHED", tmp_path / "published")
    ideas = [dict(ticker="UP", action="BUY", notional=1000.0), dict(ticker="DOWN", action="SHORT", notional=1000.0)]
    journal._save(dict(date="2026-12-03", issued_at="2026-12-03T14:00:00+00:00", status="open", frozen=True, ideas=ideas,
                       universe=["UP", "DOWN", "FLAT"], equity=25000.0, captures=[], result=None))

    def prices(*tickers):
        close = dict(UP=102.0, DOWN=99.0, FLAT=100.0)
        pd.DataFrame([dict(date="2026-12-03", ticker=t, open=100.0, close=close[t]) for t in tickers]).to_parquet(tmp_path / "prices.parquet")
    return prices


def test_a_finished_day_is_graded_from_the_model_prices(record):
    record("UP", "DOWN", "FLAT")
    assert journal.settle_all() == ["2026-12-03"]
    r = journal._load("2026-12-03")["result"]
    assert (r["ideas"], r["right"]) == (2, 2)
    assert r["pnl"] == pytest.approx(20 + 10 - 2 * 1000 * 6e-4)
    assert journal.settle_all() == []                  # graded once
    assert journal.index()["tally"]["days"] == 1


def test_a_day_whose_prices_are_not_all_in_waits(record):
    record("UP", "FLAT")
    assert journal.settle_all() == []
    assert journal._load("2026-12-03")["status"] == "open"
    record("UP", "DOWN", "FLAT")
    assert journal.settle_all() == ["2026-12-03"]


def test_the_server_job_grades_before_it_records_new_picks():
    job = (ROOT / "infra" / "aws" / "daily.sh").read_text()
    assert re.search(r"stockgpt\.journal settle.*stockgpt\.journal issue", job, re.S)
