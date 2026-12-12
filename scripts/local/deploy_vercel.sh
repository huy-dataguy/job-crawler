#!/usr/bin/env bash
# Deploy production lên Vercel: API (api/index.py → serverless) + SPA (frontend/dist).
# Nạp biến môi trường từ .env (Neon + auth) rồi `vercel --prod`.
# Lần đầu chạy sẽ hỏi liên kết project — chấp nhận default.
set -euo pipefail
cd "$(dirname "$0")/../.."

set -a; source .env; set +a
: "${DATABASE_URL:?Thêm DATABASE_URL (Neon pooled) vào .env}"
: "${AUTH_USERNAME:?Thêm AUTH_USERNAME vào .env}"
: "${AUTH_PASSWORD_HASH:?Thêm AUTH_PASSWORD_HASH vào .env}"
: "${SESSION_SECRET:?Thêm SESSION_SECRET vào .env}"

case "$AUTH_PASSWORD_HASH" in
  pbkdf2_sha256\$*) ;;
  *)
    echo "AUTH_PASSWORD_HASH sai định dạng — chạy: .venv/bin/python scripts/hash_password.py '<mat-khau>'" >&2
    exit 1
    ;;
esac

if ! vercel whoami >/dev/null 2>&1; then
  echo "Chưa đăng nhập Vercel — chạy: vercel login  (rồi gọi lại script này)" >&2
  exit 1
fi

# Env cho deployment. CLI 54: `--value` + `--yes` để chạy non-interactive,
# `--force` để ghi đè giá trị cũ. DATABASE_URL cho function runtime; phần auth
# cho API login username/password.
for kv in \
  "DATABASE_URL=$DATABASE_URL" \
  "AUTH_USERNAME=$AUTH_USERNAME" \
  "AUTH_PASSWORD_HASH=$AUTH_PASSWORD_HASH" \
  "SESSION_SECRET=$SESSION_SECRET"; do
  vercel env add "${kv%%=*}" production --value "${kv#*=}" --yes --force 2>&1 \
    | grep -vE "Removed trailing newline|Retrieving project" || true
done

if [ ! -d .vercel ]; then
  vercel link
fi
vercel --prod
echo "Xong. Kiểm tra: curl -s -o /dev/null -w '%{http_code}\\n' <URL>/api/health  # kỳ vọng 401"
