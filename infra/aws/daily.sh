#!/usr/bin/env bash
# StockGPT data refresh + run, on the AWS box (systemd: stockgpt-daily.timer, stockgpt-weekly.timer).
#   daily.sh scan     weekdays 08:40 ET and 16:45 ET (after the close: picks for the next session): new prices, Sofo World news since yesterday, SEC weekly-ish, morning scan
#   daily.sh full     Sundays: refresh SEC bulk files, full retrain and walk-forward backtest
#   daily.sh close    weekdays 16:30 ET: record option chains and consensus estimates (history we own)
set -euo pipefail
MODE=${1:-scan}
cd /srv/stockgpt/current/backend
source /etc/stockgpt/bucket.env
export STOCKGPT_DATA_DIR=/srv/stockgpt/data/raw STOCKGPT_ARTIFACT_DIR=/srv/stockgpt/artifacts
export SOFO_DATABASE_URL=$(aws ssm get-parameter --region "$AWS_REGION" --with-decryption \
  --name /stockgpt/sofo-database-url --query Parameter.Value --output text)
# News scoring with Claude Haiku 5.5: each headline scored once and cached (data/raw/llm_scores.parquet),
# at most STOCKGPT_LLM_MAX_NEW new headlines a run; anything over the cap uses the lexicon until a later run.
export ANTHROPIC_API_KEY=$(aws ssm get-parameter --region "$AWS_REGION" --with-decryption \
  --name /stockgpt/anthropic-api-key --query Parameter.Value --output text)
export STOCKGPT_LLM_SCORING=1 STOCKGPT_LLM_MODEL=claude-haiku-5-5 STOCKGPT_LLM_MAX_NEW=${STOCKGPT_LLM_MAX_NEW:-20000} STOCKGPT_LLM_MONTHLY_USD=${STOCKGPT_LLM_MONTHLY_USD:-100}
PY=/srv/stockgpt/venv/bin/python
UA="StockGPT research data@sofo.ai"
SEC=$STOCKGPT_DATA_DIR/sec
mkdir -p "$SEC"

fetch_sec() {   # SEC bulk files: one request each (fair-access friendly)
  curl -fsS -A "$UA" -o "$SEC/company_tickers_exchange.json" https://www.sec.gov/files/company_tickers_exchange.json
  sleep 1; curl -fsS -A "$UA" -o "$SEC/companyfacts.zip" https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip
  sleep 1; curl -fsS -A "$UA" -o "$SEC/submissions.zip"  https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip
  $PY -m stockgpt.sources.sec
  $PY -m stockgpt.sources.events           # filings with their publication time, read by the ranking model
}
fetch_events() {   # the same filings file, refreshed after the close so yesterday's reports are in (one request a day)
  curl -fsS -A "$UA" -o "$SEC/submissions.new" https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip \
    && mv "$SEC/submissions.new" "$SEC/submissions.zip" && $PY -m stockgpt.sources.events
}

if [[ $MODE == close ]]; then $PY -m stockgpt.sources.snapshots close; exit 0; fi
# one run at a time (timers and the Refresh button share this); 75 = another run holds the lock
exec 9>/srv/stockgpt/data/run.lock
flock -n 9 || { echo "another StockGPT run is in progress"; exit 75; }
if [[ ! -d $STOCKGPT_DATA_DIR/snapshots/premarket ]]; then $PY -m stockgpt.sources.snapshots backfill || true; fi
if [[ $MODE == full || ! -f $STOCKGPT_DATA_DIR/sec_tickers.parquet ]]; then fetch_sec; fi
if [[ -f $STOCKGPT_DATA_DIR/prices.parquet ]]; then
  $PY -m stockgpt.sources.prices --provider yahoo --update
  # after the close, today's bar must be in, or the scan would redo today instead of the next session
  # (and overwrite today's record). Yahoo can lag: retry, then give up without scanning.
  if [[ $MODE == scan && $(TZ=America/New_York date +%H%M) -ge 1615 ]]; then
    today=$(TZ=America/New_York date +%F)
    have() { $PY -c "import pandas as p;print(str(p.read_parquet('$STOCKGPT_DATA_DIR/prices.parquet',columns=['date'])['date'].max())[:10])"; }
    if $PY -c "from stockgpt.sessions import SESSION;import pandas as p;d=p.Timestamp('$today');exit(0 if d==(d-SESSION+SESSION) else 1)"; then
      for i in 1 2 3 4; do [[ $(have) == "$today" ]] && break; echo "today's bar not in yet; retry $i in 10 min"; sleep 600
        $PY -m stockgpt.sources.prices --provider yahoo --update; done
      [[ $(have) == "$today" ]] || { echo "no closing prices for $today; skipping the scan (morning run will do it)"; exit 0; }
    fi
  fi
else
  $PY -m stockgpt.sources.prices --provider yahoo --start 2016-01-01
fi
$PY -m stockgpt.sources.sofo_world --since 2018-01-01        # news, events, competitor graph
$PY -m stockgpt.sources.sofo_finance || true                 # financials, filings, earnings dates (used when coverage is sufficient)
$PY -m stockgpt.sources.macro --start 2017-01-01 --no-gdelt   # policy uncertainty, geopolitics, rates, markets
if [[ $MODE == scan ]]; then $PY -m stockgpt.sources.snapshots premarket; fi
$PY -m stockgpt.sources.assemble --start 2019-01-01
# the ranking model trained on prices since 2005 (horizon.py). Sundays it is tested year by year and refitted;
# after each close it scores the next session, and the morning run reuses that. If it fails, the scan still
# runs on the older model and says so.
HIST=$STOCKGPT_DATA_DIR/prices_history.parquet
[[ -s $HIST ]] || aws s3 cp --only-show-errors "s3://$STOCKGPT_BUCKET/data/prices_history.parquet" "$HIST" || echo "WARNING: price history not downloaded"
if [[ $MODE == scan && $(TZ=America/New_York date +%H%M) -ge 1615 || ! -s $STOCKGPT_DATA_DIR/events.parquet ]]; then
  fetch_events || echo "WARNING: company filings not refreshed"; fi
$PY -m stockgpt.horizon "$MODE" || echo "WARNING: the ranking model did not run; today's picks use the older one"
export STOCKGPT_RETRAIN_DAYS=63
if [[ $MODE == full ]]; then $PY -m stockgpt.pipeline; else $PY -m stockgpt.pipeline --scan; fi
$PY -m stockgpt.sources.street --picks || echo "analyst and insider data not refreshed"   # for the stocks on the Picks page
# the record and the learning loop: freeze pre-open picks, grade closed sessions, explain the misses
$PY -m stockgpt.journal settle || echo "WARNING: finished days were not graded"
$PY -m stockgpt.journal issue || true
# the opening-gap day trade, on paper: grade finished days, then store the next session's inputs before it opens
$PY -m stockgpt.gaptrade settle || echo "WARNING: the gap trade was not graded; the next run tries again"
$PY -m stockgpt.gaptrade freeze || echo "WARNING: the gap trade has no inputs for the next session"
$PY -m stockgpt.learn daily || echo "learning: daily grading failed"
if [[ $MODE == full ]]; then $PY -m stockgpt.learn weekly || echo "learning: weekly self-test failed"; fi
aws s3 sync --only-show-errors "$STOCKGPT_ARTIFACT_DIR/learn" "s3://$STOCKGPT_BUCKET/learn"

# every listed ticker: prices, yesterday's SEC filings, headlines, plain-language summaries, market backdrop
from() { $PY -c "import json;print(json.load(open('$STOCKGPT_DATA_DIR/sources.json')).get('$1',''))" 2>/dev/null || true; }
$PY -m stockgpt.sources.alltickers
[[ $(from filings) == "Sofo World" ]] || $PY -m stockgpt.sources.filings --days 45     # direct only where Sofo World falls short
[[ $(from news) == "Sofo World" ]] || $PY -m stockgpt.sources.headlines
$PY -m stockgpt.tracker

# keep a dated copy of every brief (what the model said before the open, for the track record)
aws s3 cp --only-show-errors "$STOCKGPT_ARTIFACT_DIR/brief.json" "s3://$STOCKGPT_BUCKET/briefs/$($PY -c "import json;print(json.load(open('$STOCKGPT_ARTIFACT_DIR/brief.json'))['scan_date'])").json"
curl -fsS -X POST http://127.0.0.1:8000/api/health >/dev/null 2>&1 || true
