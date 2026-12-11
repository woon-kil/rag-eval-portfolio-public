#!/usr/bin/env bash
# v3 회귀 감시 무인 실행(P9). P620 crontab에서 하루 한 번 부른다(설치는 사람 승인 뒤).
# .env의 WATCH_WEBHOOK_URL(Mattermost 수신 웹훅)을 읽되 화면·로그에 찍지 않는다.
set -u
cd "$(dirname "$0")/.." || exit 2
mkdir -p data/v3/watch
LOG=data/v3/watch/cron.log
{
  echo "== $(date '+%F %T')"
  if [ -f .env ]; then set -a; . ./.env; set +a; fi
  git pull --ff-only -q || { echo "git pull 실패"; exit 2; }
  PYTHONPATH=src .venv/bin/python -m ragkit.watch run
  echo "종료 코드 $?"
} >> "$LOG" 2>&1
