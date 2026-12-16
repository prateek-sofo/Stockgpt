#!/usr/bin/env bash
# The two-minute loop on the AWS box. Reads Sofo World's database directly (read-only role), so a cycle is one
# small query for rows first seen since the last cycle. Outside 04:00 to 20:00 New York time on weekdays it sleeps.
set -euo pipefail
cd /srv/stockgpt/current/backend
source /etc/stockgpt/bucket.env
export STOCKGPT_DATA_DIR=/srv/stockgpt/data/raw STOCKGPT_ARTIFACT_DIR=/srv/stockgpt/artifacts
export SOFO_DATABASE_URL=$(aws ssm get-parameter --region "$AWS_REGION" --with-decryption \
  --name /stockgpt/sofo-database-url --query Parameter.Value --output text)
export STOCKGPT_INTRADAY_SECONDS=${STOCKGPT_INTRADAY_SECONDS:-120}
# The paper account's AI desk needs the Claude key; without it the account runs on its rules alone.
export ANTHROPIC_API_KEY=$(aws ssm get-parameter --region "$AWS_REGION" --with-decryption \
  --name /stockgpt/anthropic-api-key --query Parameter.Value --output text 2>/dev/null || true)
[ -n "$ANTHROPIC_API_KEY" ] || unset ANTHROPIC_API_KEY
n=0
while true; do
  h=$(TZ=America/New_York date +%-H); d=$(TZ=America/New_York date +%u)
  if (( d <= 5 && h >= 4 && h < 20 )); then
    /srv/stockgpt/venv/bin/python -m stockgpt.intraday once || true
    # every fourth cycle (about 8 minutes): mark the paper account, apply exits, and let the AI desk meet when due
    n=$(( (n + 1) % 4 ))
    if (( n == 0 && h >= 9 && h < 17 )); then /srv/stockgpt/venv/bin/python -m stockgpt.paper >/dev/null || true; fi
    # once a day from 15:15: record the option chains the next session's tickets can need (about 3 minutes, so beside the loop)
    if (( h == 15 )); then flock -n /tmp/stockgpt-chains.lock /srv/stockgpt/venv/bin/python -m stockgpt.contracts >/dev/null 2>&1 & fi
    sleep "$STOCKGPT_INTRADAY_SECONDS"
  else
    sleep 600
  fi
done
