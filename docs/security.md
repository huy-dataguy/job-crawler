# Bảo mật — trang private, login username/password

Trang production `job-crawler-theta.vercel.app` chỉ mở khi đăng nhập đúng
username/password. Không dùng Google OAuth, Supabase Auth, hay RLS.

## Hai lớp bảo vệ

| Lớp | Ở đâu | Chống lại |
| --- | --- | --- |
| 1. AuthGate — màn đăng nhập | `frontend/src/AuthGate.tsx` | Người vô tình/ghé qua — UX mượt, không spam 401 |
| 2. API khóa toàn bộ `/api/*` | `api/index.py` → `require_user` | Ai cũng gọi được API khi có URL — mọi request cần `Authorization: Bearer <JWT>` do API cấp, sai thì **401** |

Không có RLS/PostgREST: Neon không expose HTTP data API ra browser. FastAPI là
client duy nhất của Postgres, nên enforce auth ở API là đủ.

## Luồng đăng nhập

```text
POST /api/auth/login {username, password}
   → so username + PBKDF2-HMAC-SHA256 với AUTH_PASSWORD_HASH (constant-time)
   → đúng: cấp JWT HS256 12h (SESSION_SECRET)
   → SPA giữ trong localStorage, mọi fetch gắn Bearer
   → API verify JWT nội bộ, không gọi DB/mạng cho auth
```

Sai username/password ⇒ 401, form hiện lỗi. JWT hết hạn/sai chữ ký ⇒ API 401 ⇒
SPA tự xoá session về màn đăng nhập.

## Cấu hình

`.env` (gitignored):

```bash
AUTH_USERNAME=admin
AUTH_PASSWORD_HASH=pbkdf2_sha256$260000$<salt_hex>$<hash_hex>
SESSION_SECRET=<32+ byte random>     # openssl rand -hex 32
DATABASE_URL=postgresql://...-pooler...   # Neon pooled
DATABASE_URL_UNPOOLED=postgresql://...    # Neon direct (sync/DDL)
```

Sinh hash mật khẩu:

```bash
.venv/bin/python scripts/hash_password.py 'mat-khau-moi'
# in ra AUTH_PASSWORD_HASH=... → dán vào .env / Vercel env
```

Không lưu mật khẩu plaintext trong repo. `data/LOGIN.txt` chỉ là file local
(gitignored) để bạn nhớ mật khẩu đã tạo.

## Deploy

```bash
scripts/local/deploy_vercel.sh
```

Script đẩy `DATABASE_URL`, `AUTH_USERNAME`, `AUTH_PASSWORD_HASH`,
`SESSION_SECRET` lên Vercel production rồi `vercel --prod`. Đổi giá trị env thì
`--force` trong script đã ghi đè.

## Kiểm chứng sau khi deploy

```bash
# 1. API khóa: kỳ vọng 401
curl -s -o /dev/null -w '%{http_code}\n' https://job-crawler-theta.vercel.app/api/health

# 2. Login sai: kỳ vọng 401
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  https://job-crawler-theta.vercel.app/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"sai"}'

# 3. Login đúng: lấy token → gọi API
TOKEN=$(curl -s -X POST https://job-crawler-theta.vercel.app/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<mat-khau>"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $TOKEN" \
  'https://job-crawler-theta.vercel.app/api/jobs?limit=1'
```

## Vận hành

- **Đổi mật khẩu**: chạy `scripts/hash_password.py`, cập nhật
  `AUTH_PASSWORD_HASH`, deploy lại.
- **Thu hồi mọi phiên ngay**: đổi `SESSION_SECRET`, deploy lại — JWT cũ mất
  hiệu lực.
- **Dev local không muốn login**:
  ```bash
  AUTH_DISABLED=1 .venv/bin/python -m uvicorn api.index:app --port 8133
  ```
  (`AUTH_DISABLED` bị bỏ qua trên Vercel — biến `VERCEL=1` luôn có ở đó.)
- Dashboard local (`dashboard/main.py`, port 8130) chỉ bind localhost, không
  đưa ra internet — giữ nguyên không cần auth.

## Mô hình tin cậy

- `AUTH_USERNAME`/`SESSION_SECRET`/`DATABASE_URL` chỉ nằm trong `.env`
  (gitignored) và env của Vercel — không xuống bundle.
- `AUTH_PASSWORD_HASH` là PBKDF2 260k vòng; lộ hash vẫn khó brute-force.
- JWT nằm trong `localStorage`; XSS là rủi ro duy nhất. Bundle chỉ có code của
  app, không nhúng script bên thứ ba.
- Nếu nghi lộ DB password: rotate password trong Neon Console rồi cập nhật
  `DATABASE_URL`/`DATABASE_URL_UNPOOLED` ở `.env` và Vercel.
