#!/usr/bin/env bash
# Kiểm tra cả chuỗi job-crawler sau khi mở máy: timers → crawler → sync → cloud.
# Chạy: scripts/local/check.sh   (nên đợi ~2 phút sau khi mở máy cho nhịp bù chạy xong)
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO"
now=$(date +%s)
ok=0; bad=0
mark() { if [ "$1" = "ok" ]; then echo "  ✓ $2"; ok=$((ok+1)); else echo "  ✗ $2"; bad=$((bad+1)); fi; }
age_min() { # tuổi (phút) của thời điểm cho trước "YYYY-MM-DD HH:MM:SS"
  local t; t=$(date -d "$1" +%s 2>/dev/null) || echo 99999
  echo $(( (now - t) / 60 ))
}

echo "═══ 1. Windmill (scheduler chính — UI: http://localhost:8132/runs) ═══"
if curl -fsS -m 4 http://localhost:8132/api/version >/dev/null 2>&1 \
   || curl -fsS -m 4 http://server:8000/api/version >/dev/null 2>&1; then
  echo "  ✓ Windmill đang chạy — crawl 9h/12h/14h/16h/18h (topdev :00 · itviec :02 · topcv :04) · health mỗi giờ"
else
  echo "  ✗ Windmill KHÔNG chạy → scripts/local/windmill.sh up"
fi
# Hai scheduler cùng ghi SQLite = "database is locked" + alert Telegram mà
# Windmill không thấy. Windmill phải là nơi duy nhất quyết định lịch crawl.
dup_timers=$(systemctl --user list-unit-files 'job-crawler-*.timer' --state=enabled --no-legend 2>/dev/null | awk '{print $1}')
if [ -n "$dup_timers" ]; then
  mark bad "systemd timer đang bật song song Windmill: $(echo $dup_timers) → systemctl --user disable --now $dup_timers"
else
  echo "  ✓ systemd timers crawl/deep/companies/sync đã tắt (Windmill là scheduler duy nhất)"
fi
echo

echo "═══ 2. Dashboard local (localhost:8130) ═══"
if [ ! -d /run/systemd ]; then
  echo "  (bỏ qua — đang chạy trong container, dashboard là việc của host)"
elif [ "$(systemctl --user is-active job-crawler-dashboard.service)" = "active" ] \
   && curl -fsS -m 5 localhost:8130/api/health >/dev/null 2>&1; then
  mark ok "dashboard đang chạy"
else
  mark bad "dashboard KHÔNG chạy → systemctl --user restart job-crawler-dashboard"
fi

echo "═══ 3. Crawler: lượt chạy cuối TỪNG NGUỒN (từ crawl_runs) ═══"
sec3=$(.venv/bin/python - <<'PYEOF'
import sqlite3, datetime, pathlib
db = pathlib.Path(__file__ if False else ".") / "data" / "job_crawler.db"
conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
rows = conn.execute("""
  SELECT source, status, finished_at FROM crawl_runs r
  WHERE finished_at IS NOT NULL
    AND id = (SELECT MAX(id) FROM crawl_runs r2
              WHERE r2.source = r.source AND r2.finished_at IS NOT NULL)""").fetchall()
conn.close()
now = datetime.datetime.now(datetime.timezone.utc)
for source, status, ts in rows:
    dt = datetime.datetime.fromisoformat(ts)
    age = int((now - dt).total_seconds() // 60)
    # Crawl 5 lượt/ngày + companies 2 lượt/ngày → cho phép 18 giờ.
    limit = 1080
    if age > limit:
        print(f"BAD|{source}|lượt cuối {age} phút trước — QUÁ CŨ (máy mới mở? đợi nhịp bù)")
    elif status in ("ok", "partial"):
        print(f"OK|{source}|{status}, {age} phút trước")
    else:
        print(f"BAD|{source}|lỗi ({status}) {age} phút trước — lặp lại nhiều nhịp → parser hỏng, xem journalctl --user -u job-crawler-crawl -n 50")
PYEOF
)
echo "$sec3" | sort | while IFS='|' read -r mark src msg; do [ -n "$mark" ] && echo "  $([ "$mark" = OK ] && echo ✓ || echo ✗) $src: $msg"; done
bad=$((bad + $(echo "$sec3" | grep -c '^BAD')))
ok=$((ok + $(echo "$sec3" | grep -c '^OK')))
echo

echo "═══ 4. Sync lên Neon vừa chạy OK? ═══"
last_sync=$(.venv/bin/python -c "
import json, pathlib
p = pathlib.Path('data/neon_sync_state.json')
print(json.loads(p.read_text()).get('last_sync', '')) if p.exists() else None" 2>/dev/null)
if [ -n "$last_sync" ]; then
  m=$(age_min "$last_sync")
  if [ "$m" -lt 35 ] 2>/dev/null; then
    mark ok "sync OK cuối: $last_sync (${m} phút trước)"
  else
    mark bad "sync cũ ${m} phút (>35) — chạy tay: source .env && .venv/bin/python scripts/sync_neon.py"
  fi
else
  mark bad "chưa có state sync — chạy tay: source .env && .venv/bin/python scripts/sync_neon.py"
fi

echo "═══ 5. Đầu cuối: cloud có bám kịp SQLite local? ═══"
set -a; source .env 2>/dev/null; set +a
NEON_URL="${DATABASE_URL:-${DATABASE_URL_UNPOOLED:-}}"
if [ -n "$NEON_URL" ]; then
  result=$(NEON_URL="$NEON_URL" .venv/bin/python - <<'EOF' 2>/dev/null
import os, sqlite3
from datetime import datetime, timezone
import psycopg2

def age_min(ts):
    if ts is None:
        return 999999
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return int((datetime.now(ts.tzinfo) - ts).total_seconds() // 60)

pg = psycopg2.connect(os.environ["NEON_URL"], connect_timeout=10)
cur = pg.cursor()
cur.execute("SELECT max(last_seen_at), count(*) FROM jobs")
cloud_ts, n = cur.fetchone()
pg.close()
local = sqlite3.connect("file:data/job_crawler.db?mode=ro", uri=True)
local_ts = local.execute("SELECT max(last_seen_at) FROM jobs").fetchone()[0]
local.close()
print(f"{age_min(cloud_ts)}|{age_min(local_ts)}|{n}")
EOF
)
  cloud_age="${result%%|*}"; rest="${result#*|}"; local_age="${rest%%|*}"; njobs="${rest##*|}"
  if [ -n "$cloud_age" ] && [ -n "$local_age" ] && [ "$cloud_age" -le $((local_age + 15)) ] 2>/dev/null; then
    mark ok "Neon bám local: cloud ${cloud_age} phút / local ${local_age} phút (${njobs} job)"
  else
    mark bad "cloud cũ ${cloud_age:-?} phút vs local ${local_age:-?} phút — sync chưa tới, xem mục 4"
  fi
else
  mark bad "thiếu DATABASE_URL trong .env"
fi

echo
echo "Tổng: $ok OK, $bad vấn đề."
[ "$bad" = "0" ] || exit 1
