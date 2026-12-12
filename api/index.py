"""API production cho Vercel serverless — Neon Postgres thay SQLite.

Cùng contract với dashboard/main.py local để frontend dùng nguyên: mọi endpoint
/api/*, tham số và ngữ nghĩa lọc giữ nguyên. Khác biệt kiến trúc:
- Các hàm Python SQLite (province_matches/role_matches/open_condition) đã được
  sync script precompute thành cột: provinces text[], roles text[],
  effective_status/effective_open → ở đây chỉ lọc bằng index.
- Tìm từ khóa bỏ dấu trên cột search (đủ cho quy mô ~vài nghìn job).
- Kết nối Neon pooler qua env DATABASE_URL (PgBouncer transaction mode).
- Bảo mật: mọi request phải mang Bearer JWT do API tự cấp sau khi đăng nhập
  username/password — xem require_user bên dưới. Đây là lớp enforce thật sự;
  AuthGate phía frontend chỉ là UX.

Chạy local: DATABASE_URL=... uvicorn api.index:app --port 8131
(bỏ qua login khi dev: AUTH_DISABLED=1 — chỉ có tác dụng ngoài Vercel)
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import threading
import time
import unicodedata
from datetime import datetime, timedelta

import jwt
import psycopg2
import psycopg2.extras
import psycopg2.pool
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel


# ---- Xác thực: username/password → JWT nội bộ ------------------------------
#
# Một tài khoản quản trị (AUTH_USERNAME + AUTH_PASSWORD_HASH PBKDF2). Frontend
# POST /api/auth/login, nhận JWT HS256 12h, gắn Bearer cho mọi request. Mật
# khẩu chỉ lưu dạng hash trong env; so sánh constant-time.

SESSION_ISSUER = "job-crawler"
SESSION_TTL_SECONDS = int(os.environ.get("SESSION_TTL_SECONDS", "43200"))  # 12h


def _session_secret() -> str:
    secret = (os.environ.get("SESSION_SECRET") or "").strip()
    if not secret:
        raise HTTPException(503, "API chưa cấu hình auth: cần SESSION_SECRET")
    return secret


def _password_hash() -> tuple[str, str]:
    username = (os.environ.get("AUTH_USERNAME") or "").strip()
    encoded = (os.environ.get("AUTH_PASSWORD_HASH") or "").strip()
    if not (username and encoded):
        raise HTTPException(
            503, "API chưa cấu hình auth: cần AUTH_USERNAME, AUTH_PASSWORD_HASH")
    return username, encoded


def _password_ok(username: str, password: str) -> bool:
    expected_user, encoded = _password_hash()
    if not hmac.compare_digest(username.strip(), expected_user):
        return False
    try:
        algo, iters, salt_hex, hash_hex = encoded.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        got = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex),
            int(iters))
        return hmac.compare_digest(got, bytes.fromhex(hash_hex))
    except (ValueError, TypeError):
        return False


def _verify_session(token: str) -> str:
    """Trả về username nếu JWT nội bộ hợp lệ; ngược lại 401."""
    try:
        payload = jwt.decode(
            token, _session_secret(), algorithms=["HS256"], issuer=SESSION_ISSUER,
            options={"require": ["exp", "iat", "sub"]})
    except jwt.PyJWTError:
        raise HTTPException(401, "Phiên đăng nhập không hợp lệ hoặc đã hết hạn",
                            headers={"WWW-Authenticate": "Bearer"})
    username = str(payload.get("username") or payload.get("sub") or "").strip()
    if not username:
        raise HTTPException(401, "Phiên đăng nhập không hợp lệ",
                            headers={"WWW-Authenticate": "Bearer"})
    return username


def require_user(request: Request, authorization: str = Header(default="")) -> str:
    """Dependency gắn cho mọi route — trả về username đã verify, hoặc 401."""
    # Route đăng nhập phải gọi được khi chưa có JWT.
    if request.url.path == "/api/auth/login":
        return "public"
    if os.environ.get("AUTH_DISABLED") == "1" and os.environ.get("VERCEL") != "1":
        return "local"  # chỉ để dev máy cá nhân khỏi đặt token
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, "Thiếu Bearer token — hãy đăng nhập",
                            headers={"WWW-Authenticate": "Bearer"})
    return _verify_session(token.strip())


class LoginIn(BaseModel):
    username: str
    password: str


app = FastAPI(title="Job Hunt API", version="1.2.0",
              dependencies=[Depends(require_user)])


@app.post("/api/auth/login")
def auth_login(body: LoginIn):
    """Đổi username/password lấy JWT nội bộ 12h."""
    secret = _session_secret()
    if not _password_ok(body.username, body.password):
        time.sleep(0.25)  # giảm tốc brute-force cơ bản
        raise HTTPException(401, "Sai tài khoản hoặc mật khẩu")
    username = (os.environ.get("AUTH_USERNAME") or "").strip()
    now = int(time.time())
    exp = now + SESSION_TTL_SECONDS
    token = jwt.encode(
        {"sub": username, "username": username, "iat": now, "exp": exp,
         "iss": SESSION_ISSUER},
        secret, algorithm="HS256")
    return {"token": token, "username": username, "exp": exp}


ROLE_SLUGS = ["de", "backend", "fullstack", "ds"]
EXP_BUCKETS = [("0", "Fresher / Không YC", 0), ("1", "≤ 1 năm", 1),
               ("2", "≤ 2 năm", 2), ("3", "≤ 3 năm", 3), ("5", "≤ 5 năm", 5)]
LEVELS = ["intern", "fresher", "junior", "middle", "senior", "lead", "manager"]
COMPANY_BUCKETS = ["<50", "50-100", "101-150", "151-300", "301-1000", "1000+"]
PROVINCE_PRIORITY = {"Hồ Chí Minh": 0, "Hà Nội": 1, "Đà Nẵng": 2}

# Tìm kiếm không dấu: FTS SQLite bỏ dấu tự động, còn Postgres thì không. Chuẩn
# hóa cả cột lẫn từ khóa để "cong ty co phan" khớp "CÔNG TY CỔ PHẦN".
_FOLD_FROM = (
    "àáảãạăằắẳẵặâầấẩẫậ"
    "èéẻẽẹêềếểễệ"
    "ìíỉĩị"
    "òóỏõọôồốổỗộơờớởỡợ"
    "ùúủũụưừứửữự"
    "ỳýỷỹỵ"
    "đ"
)
_FOLD_TO = "a" * 17 + "e" * 11 + "i" * 5 + "o" * 17 + "u" * 11 + "y" * 5 + "d"


def _fold_sql(column: str) -> str:
    return f"translate(lower(COALESCE({column}, '')), '{_FOLD_FROM}', '{_FOLD_TO}')"


def _fold_text(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


MARK_CONDS = {
    "unseen": "COALESCE(m.viewed,0)=0 AND COALESCE(m.applied,0)=0 AND COALESCE(m.hidden,0)=0",
    "viewed": "COALESCE(m.viewed,0)=1 AND COALESCE(m.applied,0)=0 AND COALESCE(m.hidden,0)=0",
    "applied": "COALESCE(m.applied,0)=1",
    "hidden": "COALESCE(m.hidden,0)=1",
    "starred": "COALESCE(m.starred,0)=1",
}


class _DictConn(psycopg2.extensions.connection):
    """Mọi cursor mặc định trả dict (RealDictRow) — tiện rowjson."""
    def cursor(self, *args, **kwargs):
        kwargs.setdefault("cursor_factory", psycopg2.extras.RealDictCursor)
        return super().cursor(*args, **kwargs)


_POOL_LOCK = threading.Lock()
_POOLS: dict[str, psycopg2.pool.ThreadedConnectionPool] = {}
_LAST_USED: dict[int, float] = {}
_IDLE_CHECK = 120.0


def _pool_for(url: str) -> psycopg2.pool.ThreadedConnectionPool:
    pool = _POOLS.get(url)
    if pool is None:
        with _POOL_LOCK:
            pool = _POOLS.get(url)
            if pool is None:
                pool = psycopg2.pool.ThreadedConnectionPool(
                    1, 8, url, connect_timeout=10,
                    connection_factory=_DictConn)
                _POOLS[url] = pool
    return pool


class _PooledConn:
    def __init__(self, pool, raw):
        self._pool = pool
        self._raw = raw

    def __getattr__(self, name):
        return getattr(self._raw, name)

    def close(self):
        raw = self._raw
        if raw is None:
            return
        self._raw = None
        if not raw.autocommit:
            try:
                raw.rollback()
            except Exception:
                try:
                    raw.close()
                except Exception:
                    pass
                return
        _LAST_USED[id(raw)] = time.monotonic()
        try:
            self._pool.putconn(raw)
        except Exception:
            _LAST_USED.pop(id(raw), None)
            try:
                raw.close()
            except Exception:
                pass


def _valid_conn(raw) -> bool:
    last = _LAST_USED.get(id(raw))
    if last is None or time.monotonic() - last < _IDLE_CHECK:
        return True
    try:
        with raw.cursor() as cur:
            cur.execute("SELECT 1")
        _LAST_USED[id(raw)] = time.monotonic()
        return True
    except Exception:
        return False


def db():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise HTTPException(503, "Thiếu DATABASE_URL")
    pool = _pool_for(url)
    raw = pool.getconn()
    raw.autocommit = True
    if id(raw) not in _LAST_USED:
        # Neon pooler không nhận `options` startup param → SET sau khi connect.
        # Chỉ làm một lần cho mỗi physical connection.
        with raw.cursor() as cur:
            cur.execute("SET statement_timeout=20000")
    if not _valid_conn(raw):
        _LAST_USED.pop(id(raw), None)
        try:
            raw.close()
        except Exception:
            pass
        try:
            pool.putconn(raw, close=True)
        except Exception:
            pass
        raw = pool.getconn()
        raw.autocommit = True
    return _PooledConn(pool, raw)


def _clean(v):
    if isinstance(v, datetime):
        return v.isoformat()
    return v


def rowjson(r):
    return {k: _clean(v) for k, v in dict(r).items()}


def _filtered(q="", source="", category="", exp="", tag="", skill="", level="",
              salary_min=0.0, it_only=1, since_hours=336, company_size="",
              relevance_min=0, company="", company_url="", company_key="",
              status="open", city="", work_mode="", role="", first_seen_hours=0,
              first_seen_today=0):
    """Build WHERE chung cho jobs/meta/stats/trend — mirror dashboard local."""
    where, params = ["1=1"], []
    if status not in ("open", "closed", "unknown", "all"):
        raise HTTPException(422, "status phải là open/closed/unknown/all")
    if status != "all":
        where.append("jobs.effective_status=%s")
        params.append(status)
    if it_only:
        where.append("jobs.is_it=1")
    if city:
        if city == "__unknown__":
            where.append("cardinality(jobs.provinces)=0")
        else:
            where.append("%s = ANY(jobs.provinces)")
            params.append(city)
    if work_mode:
        where.append("jobs.work_mode=%s"); params.append(work_mode)
    role_slugs = [s for s in (role or "").split(",") if s in ROLE_SLUGS]
    if role:
        if not role_slugs:
            raise HTTPException(422, "role phải là danh sách: " + ",".join(ROLE_SLUGS))
        where.append("jobs.roles && %s::text[]")
        params.append(role_slugs)
    if relevance_min:
        where.append("COALESCE(jobs.relevance,0) >= %s"); params.append(relevance_min)
    if source:
        where.append("jobs.source=%s"); params.append(source)
    if company_key:
        where.append("jobs.company_key=%s"); params.append(company_key)
    elif company:
        if company_url:
            # Legacy fallback for old bookmarked links; new UI uses company_key.
            where.append("(jobs.company=%s OR jobs.company_url=%s)")
            params.extend([company, company_url])
        else:
            where.append("jobs.company=%s"); params.append(company)
    elif company_url:
        where.append("jobs.company_url=%s"); params.append(company_url)
    if category:
        where.append("jobs.category=%s"); params.append(category)
    if exp:
        for value, _name, years in EXP_BUCKETS:
            if value == exp:
                where.append("jobs.exp_min <= %s"); params.append(years)
                break
    if level:
        where.append("jobs.level=%s"); params.append(level)
    if salary_min:
        where.append("jobs.salary_max IS NOT NULL AND jobs.salary_max >= %s")
        params.append(salary_min)
    if skill:
        where.append("jobs.skills @> %s::jsonb"); params.append(json.dumps([skill]))
    if tag:
        where.append("jobs.tags @> %s::jsonb"); params.append(json.dumps([tag]))
    if first_seen_hours:
        # Thời điểm crawler PHÁT HIỆN job (first_seen_at) — khác posted_at là
        # ngày đăng trên nguồn; lọc "việc mới trong hôm nay" theo crawler.
        where.append("jobs.first_seen_at >= now() - make_interval(hours => %s)"
                     " AND jobs.first_seen_at <= now()")
        params.append(first_seen_hours)
    if first_seen_today:
        # "Hôm nay" = từ 00:00 giờ Việt Nam — khác cửa sổ trượt 24h.
        where.append("jobs.first_seen_at >= "
                     "(date_trunc('day', now() AT TIME ZONE 'Asia/Ho_Chi_Minh')"
                     " AT TIME ZONE 'Asia/Ho_Chi_Minh')"
                     " AND jobs.first_seen_at <= now()")
    for term in [t for t in (q or "").split() if t.strip()][:8]:
        folded = _fold_text(term)
        if folded:
            where.append(_fold_sql("jobs.search") + " LIKE %s")
            params.append(f"%{folded}%")
    if since_hours:
        where.append("jobs.posted_at >= now() - make_interval(hours => %s)"
                     " AND jobs.posted_at <= now()")
        params.append(since_hours)
        if status == "open":
            where.append("jobs.date_source='structured'")
    if company_size:
        where.append("EXISTS (SELECT 1 FROM company_groups g"
                     " WHERE g.company_key=jobs.company_key AND g.bucket=%s)")
        params.append(company_size)
    return " AND ".join(where), params


JOB_SELECT = """SELECT jobs.source, jobs.source_id, jobs.title, jobs.company, jobs.url,
       jobs.city, jobs.salary, jobs.experience, jobs.exp_min, jobs.category,
       jobs.tags, jobs.skills, jobs.is_it, jobs.level, jobs.salary_min, jobs.salary_max,
       jobs.posted_text, jobs.posted_at, jobs.relevance, jobs.matched,
       jobs.first_seen_at, jobs.last_seen_at, jobs.is_new, jobs.status,
       jobs.status_reason, jobs.valid_through, jobs.date_source,
       jobs.detail_checked_at, jobs.work_mode, jobs.employment_type, jobs.company_url,
       jobs.effective_status, jobs.company_key, jobs.roles,
       g.size_raw AS company_size_raw, g.bucket AS company_bucket,
       g.num_employees AS company_num_employees,
       COALESCE(m.viewed,0) AS viewed, COALESCE(m.hidden,0) AS hidden,
       COALESCE(m.applied,0) AS applied, COALESCE(m.starred,0) AS starred
FROM jobs LEFT JOIN job_marks m ON m.source=jobs.source AND m.source_id=jobs.source_id
     LEFT JOIN company_groups g ON g.company_key=jobs.company_key"""


@app.get("/api/jobs")
def api_jobs(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
             source="", q="", category="", exp="", tag="", skill="", level="",
             salary_min: float = 0.0, it_only: int = 1, show_hidden: int = 0,
             company_size="", since_hours: int = 336, sort="posted",
             relevance_min: int = 0, mark="all",
             company="", company_url="", company_key="", status="open", city="",
             work_mode="", role="", first_seen_hours: int = 0, first_seen_today: int = 0):
    where, params = _filtered(q=q, source=source, category=category, exp=exp,
                              tag=tag, skill=skill, level=level, salary_min=salary_min,
                              it_only=it_only, since_hours=since_hours,
                              company_size=company_size, relevance_min=relevance_min,
                              company=company, company_url=company_url,
                              company_key=company_key, status=status, city=city,
                              work_mode=work_mode, role=role,
                              first_seen_hours=first_seen_hours, first_seen_today=first_seen_today)
    if mark in MARK_CONDS:
        where += f" AND {MARK_CONDS[mark]}"
    elif not show_hidden:
        where += " AND COALESCE(m.hidden,0)=0"
    order = {"new": "jobs.last_seen_at DESC",
             "discovered": "jobs.first_seen_at DESC",
             "salary": "jobs.salary_max DESC NULLS LAST",
             "size": ("CASE g.bucket WHEN '<50' THEN 1 WHEN '50-100' THEN 2"
                      " WHEN '101-150' THEN 3 WHEN '151-300' THEN 4"
                      " WHEN '301-1000' THEN 5 WHEN '1000+' THEN 6 ELSE 7 END,"
                      " g.name, jobs.posted_at DESC NULLS LAST"),
             "company": "g.name, jobs.posted_at DESC NULLS LAST",
             "relevance": "COALESCE(jobs.relevance,0) DESC, jobs.posted_at DESC NULLS LAST"
             }.get(sort, "jobs.posted_at DESC NULLS LAST")
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM jobs LEFT JOIN job_marks m"
                        " ON m.source=jobs.source AND m.source_id=jobs.source_id"
                        f" WHERE {where}", params)
            total = cur.fetchone()["count"]
            cur.execute(f"{JOB_SELECT} WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s",
                        params + [limit, offset])
            rows = [rowjson(r) for r in cur.fetchall()]
        return JSONResponse({"total": total, "jobs": rows})
    finally:
        conn.close()


@app.get("/api/meta")
def api_meta(source="", q="", category="", exp="", tag="", skill="", level="",
             salary_min: float = 0.0, it_only: int = 1, since_hours: int = 336,
             relevance_min: int = 0, company="", company_url="", company_key="",
             status="open", city="", work_mode="", company_size="", role="",
             first_seen_hours: int = 0, first_seen_today: int = 0):
    where, params = _filtered(q=q, source=source, category=category, exp=exp, tag=tag,
                              skill=skill, level=level, salary_min=salary_min,
                              it_only=it_only, since_hours=since_hours,
                              company_size=company_size, relevance_min=relevance_min,
                              company=company, company_url=company_url,
                              company_key=company_key, status=status,
                              city=city, work_mode=work_mode, role=role,
                              first_seen_hours=first_seen_hours, first_seen_today=first_seen_today)
    where_no_role, params_no_role = _filtered(
        q=q, source=source, category=category, exp=exp, tag=tag, skill=skill,
        level=level, salary_min=salary_min, it_only=it_only, since_hours=since_hours,
        company_size=company_size, relevance_min=relevance_min, company=company,
        company_url=company_url, company_key=company_key, status=status, city=city,
        work_mode=work_mode, role="",
        first_seen_hours=first_seen_hours, first_seen_today=first_seen_today)
    where_size, params_size = _filtered(
        q=q, source=source, category=category, exp=exp, tag=tag, skill=skill,
        level=level, salary_min=salary_min, it_only=it_only, since_hours=since_hours,
        company_size="", relevance_min=relevance_min, company=company,
        company_url=company_url, company_key=company_key, status=status, city=city,
        work_mode=work_mode, role=role,
        first_seen_hours=first_seen_hours, first_seen_today=first_seen_today)
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT source FROM jobs ORDER BY 1")
            out = {"sources": [r["source"] for r in cur.fetchall()]}
            cur.execute(f"""WITH j AS (SELECT category, exp_min, level FROM jobs
                           WHERE {where})
                SELECT 'category' kind, category k, count(*) n FROM j
                  WHERE category != '' GROUP BY 2
                UNION ALL
                SELECT 'experience', CASE WHEN exp_min<=0 THEN '0'
                       WHEN exp_min>=5 THEN '5+' ELSE exp_min::int::text END,
                       count(*) FROM j WHERE exp_min IS NOT NULL GROUP BY 2
                UNION ALL
                SELECT 'level', level, count(*) FROM j
                  WHERE level IS NOT NULL AND level != '' GROUP BY 2""", params)
            meta_rows = cur.fetchall()
            out["categories"] = [{"name": r["k"], "n": r["n"]}
                                 for r in sorted((r for r in meta_rows if r["kind"] == "category"),
                                                 key=lambda r: -r["n"])[:30]]
            exp_rows = {r["k"]: r["n"] for r in meta_rows if r["kind"] == "experience"}
            out["experience"] = [{"value": v, "name": name,
                                  "n": exp_rows.get("5+" if v == "5" else v, 0)}
                                 for v, name, _y in EXP_BUCKETS]
            lv = {r["k"]: r["n"] for r in meta_rows if r["kind"] == "level"}
            out["levels"] = [{"value": x, "n": lv.get(x, 0)} for x in LEVELS]
            cur.execute(f"SELECT skills, tags FROM jobs WHERE {where} LIMIT 5000", params)
            skills, tags = {}, {}
            for r in cur.fetchall():
                for s in (r["skills"] or []):
                    if s and len(s) > 2:
                        skills[s] = skills.get(s, 0) + 1
                for t in (r["tags"] or []):
                    if t and len(t) > 2:
                        tags[t] = tags.get(t, 0) + 1
            out["top_skills"] = [{"name": k, "n": v} for k, v in
                                 sorted(skills.items(), key=lambda kv: -kv[1])[:40]]
            out["top_tags"] = [{"name": k, "n": v} for k, v in
                               sorted(tags.items(), key=lambda kv: -kv[1])[:40]]
            role_cols = ", ".join(
                f"count(*) FILTER (WHERE roles && %s::text[]) AS r{i}"
                for i in range(len(ROLE_SLUGS)))
            cur.execute(f"SELECT {role_cols} FROM jobs WHERE {where_no_role}",
                        [[slug] for slug in ROLE_SLUGS] + params_no_role)
            rc = cur.fetchone()
            out["role_counts"] = {slug: rc[f"r{i}"]
                                  for i, slug in enumerate(ROLE_SLUGS)}
            cur.execute(f"""SELECT g.bucket, count(*) n
                FROM jobs JOIN company_groups g ON g.company_key=jobs.company_key
                WHERE {where_size} AND COALESCE(g.bucket,'')<>'' GROUP BY 1""",
                        params_size)
            size_counts = {r["bucket"]: r["n"] for r in cur.fetchall()}
            out["company_sizes"] = [{"bucket": b, "n": size_counts.get(b, 0)}
                                    for b in COMPANY_BUCKETS]
            out["it_count"] = 0
            out["non_it_count"] = 0
            cur.execute("SELECT count(*) FILTER (WHERE is_it=1) a,"
                        " count(*) FILTER (WHERE is_it=0) b FROM jobs")
            itrow = cur.fetchone()
            out["it_count"], out["non_it_count"] = itrow["a"], itrow["b"]
        return JSONResponse(out)
    finally:
        conn.close()


@app.get("/api/stats")
def api_stats(source="", q="", category="", exp="", tag="", skill="", level="",
              salary_min: float = 0.0, it_only: int = 1, since_hours: int = 336,
              relevance_min: int = 0, company="", company_url="", company_key="",
              status="open", city="", work_mode="", company_size="", role="",
              first_seen_hours: int = 0, first_seen_today: int = 0):
    where, params = _filtered(q=q, source=source, category=category, exp=exp, tag=tag,
                              skill=skill, level=level, salary_min=salary_min,
                              it_only=it_only, since_hours=since_hours,
                              company_size=company_size, relevance_min=relevance_min,
                              company=company, company_url=company_url,
                              company_key=company_key, status=status,
                              city=city, work_mode=work_mode, role=role,
                              first_seen_hours=first_seen_hours, first_seen_today=first_seen_today)
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) total,"
                        " count(*) FILTER (WHERE effective_status='open') active,"
                        " count(*) FILTER (WHERE posted_at >= now() - interval '24 hours') last24,"
                        " count(DISTINCT company_key) FILTER (WHERE company_key IS NOT NULL) companies"
                        f" FROM jobs WHERE {where}", params)
            row = cur.fetchone()
            out = {**dict(row), "new_24h": row.get("last24", 0),
                   "generated_at": datetime.now().astimezone().isoformat(timespec="seconds")}
            cur.execute("SELECT CASE WHEN exp_min<=0 THEN '0' WHEN exp_min>=5 THEN '5+'"
                        " ELSE exp_min::int::text END experience, count(*) n FROM jobs"
                        f" WHERE {where} AND exp_min IS NOT NULL GROUP BY 1"
                        " ORDER BY MIN(exp_min)", params)
            out["top_exp"] = out["topcv_top_exp"] = [dict(r) for r in cur.fetchall()]
            cur.execute(f"SELECT category, count(*) n FROM jobs WHERE {where}"
                        " AND category != '' GROUP BY 1 ORDER BY n DESC LIMIT 12", params)
            cats = [dict(r) for r in cur.fetchall()]
            out["top_categories"] = out["itviec_top_categories"] = cats
            queue_cols = ", ".join(
                f"count(*) FILTER (WHERE {cond}) AS {k}"
                for k, cond in MARK_CONDS.items())
            cur.execute("SELECT " + queue_cols + " FROM jobs"
                        " LEFT JOIN job_marks m"
                        " ON m.source=jobs.source AND m.source_id=jobs.source_id"
                        f" WHERE {where}", params)
            out["queue"] = dict(cur.fetchone())
        return JSONResponse(out)
    finally:
        conn.close()


@app.get("/api/trend")
def api_trend(days: int = Query(14, ge=1, le=60), q: str = "", source: str = "",
              category: str = "", exp: str = "", tag: str = "", skill: str = "",
              level: str = "", salary_min: float = 0, it_only: int = 1,
              relevance_min: int = 0, company: str = "", company_url: str = "",
              company_key: str = "", status: str = "open", city: str = "",
              work_mode: str = "", company_size: str = "", role: str = "",
              first_seen_hours: int = 0, first_seen_today: int = 0):
    """Trend việc mới/ngày — tôn trọng filter hiện tại (trừ since_hours)."""
    where, params = _filtered(q=q, source=source, category=category, exp=exp, tag=tag,
                              skill=skill, level=level, salary_min=salary_min,
                              it_only=it_only, since_hours=0, company_size=company_size,
                              relevance_min=relevance_min, company=company,
                              company_url=company_url, company_key=company_key,
                              status=status, city=city, work_mode=work_mode, role=role,
                              first_seen_hours=first_seen_hours, first_seen_today=first_seen_today)
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT source FROM jobs ORDER BY 1")
            sources = [r["source"] for r in cur.fetchall()]
            cur.execute(f"SELECT (posted_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date d,"
                        f" source, count(*) n FROM jobs WHERE {where}"
                        " AND posted_at >= now() - make_interval(days => %s)"
                        " GROUP BY 1, 2 ORDER BY 1", params + [days])
            agg = {}
            for r in cur.fetchall():
                agg.setdefault(str(r["d"]), {})[r["source"]] = r["n"]
        return JSONResponse({"sources": sources,
                             "days": [{"date": k, **{s: v.get(s, 0) for s in sources}}
                                      for k, v in sorted(agg.items())]})
    finally:
        conn.close()


@app.get("/api/job/{source}/{source_id}")
def api_job_detail(source: str, source_id: str):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM jobs WHERE source=%s AND source_id=%s",
                        (source, source_id))
            row = cur.fetchone()
        if not row:
            raise HTTPException(404, "Job not found")
        return JSONResponse(rowjson(row))
    finally:
        conn.close()


class MarkBody(BaseModel):
    source: str
    source_id: str
    viewed: int | None = None
    hidden: int | None = None
    applied: int | None = None
    starred: int | None = None


@app.post("/api/mark")
def api_mark(body: MarkBody):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("""INSERT INTO job_marks(source, source_id, viewed, hidden, applied, starred, marked_at)
                           VALUES (%s,%s,%s,%s,%s,%s,now())
                           ON CONFLICT (source, source_id) DO UPDATE SET
                             viewed=COALESCE(%s, job_marks.viewed),
                             hidden=COALESCE(%s, job_marks.hidden),
                             applied=COALESCE(%s, job_marks.applied),
                             starred=COALESCE(%s, job_marks.starred),
                             marked_at=now()
                           RETURNING viewed, hidden, applied, starred""",
                        (body.source, body.source_id,
                         body.viewed or 0, body.hidden or 0, body.applied or 0,
                         body.starred or 0,
                         body.viewed, body.hidden, body.applied, body.starred))
            out = dict(cur.fetchone())
        conn.commit()
        return {"ok": True, **out}
    finally:
        conn.close()


@app.get("/api/locations")
def api_locations():
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT p FROM jobs, unnest(provinces) p")
            provs = {r["p"] for r in cur.fetchall()}
            cur.execute("SELECT DISTINCT p FROM company_groups, unnest(provinces) p")
            provs |= {r["p"] for r in cur.fetchall()}
        ordered = sorted(provs, key=lambda n: (PROVINCE_PRIORITY.get(n, 3), n))
        return {"provinces": [{"value": n, "label": "TP. Hồ Chí Minh" if n == "Hồ Chí Minh" else n}
                              for n in ordered]}
    finally:
        conn.close()


@app.get("/api/health")
def api_health():
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) total_jobs,"
                        " count(*) FILTER (WHERE effective_status='open') verified_open,"
                        " count(*) FILTER (WHERE detail_checked_at IS NOT NULL) detail_checked,"
                        " count(*) FILTER (WHERE effective_status='open'"
                        "   AND date_source='structured'"
                        "   AND posted_at >= now() - interval '14 days'"
                        "   AND posted_at <= now()) recent_open,"
                        " (SELECT count(*) FROM company_directory) company_profiles FROM jobs")
            counts = dict(cur.fetchone())
            run_sources = ("itviec", "topcv", "topdev", "companies")
            cur.execute("SELECT DISTINCT ON (source) source, status, finished_at, note"
                        " FROM crawl_runs WHERE source = ANY(%s)"
                        " AND finished_at IS NOT NULL"
                        " ORDER BY source, id DESC", (list(run_sources),))
            runs = {r["source"]: r for r in cur.fetchall()}
            sources = []
            for src in run_sources:
                r = runs.get(src)
                item = dict(r) if r else {"source": src, "status": "never_run"}
                # Khớp lịch thật: crawl 5 lượt/ngày (gap tối đa 15h), companies
                # 2 lượt/ngày (gap 12h). Dùng 18h như pipeline health_check,
                # tránh chấm đỏ oan giữa các lượt.
                item["healthy"] = bool(r and r["status"] in ("ok", "partial")
                                       and r["finished_at"]
                                       and datetime.now(r["finished_at"].tzinfo) - r["finished_at"]
                                       < timedelta(hours=18))
                sources.append(item)
        return {"status": "ok" if all(s["healthy"] for s in sources) else "degraded",
                "sources": sources, "counts": counts,
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    finally:
        conn.close()


# ---- Công ty ----------------------------------------------------------------

_CO_EMPTY = "('','unknown','n/a','na','null','none','-','—')"


def _company_jobs_cte(city=""):
    """Live open-job counts keyed by company_key, never by display name."""
    cond = "effective_status='open' AND is_it=1 AND company_key IS NOT NULL"
    params = []
    if city == "__unknown__":
        # Công ty unknown phải không có job ở tỉnh đã nhận diện.
        cond += " AND cardinality(provinces)>0"
    elif city:
        cond += " AND %s = ANY(provinces)"
        params.append(city)
    return (f"WITH j AS (SELECT company_key, count(*) n FROM jobs"
            f" WHERE {cond} GROUP BY 1)"), params


def _company_where(q="", source="", bucket="", hiring=0, it_only=0, city="",
                   missing_fields="", missing_mode="all", city_is_unknown=False):
    where, params = ["1=1"], []
    if source:
        where.append("%s = ANY(g.sources)"); params.append(source)
    if bucket:
        where.append("g.bucket=%s"); params.append(bucket)
    if q:
        folded = _fold_text(q)
        where.append("(g.name_folded LIKE %s OR g.slug LIKE %s OR g.industry LIKE %s)")
        params.extend([f"%{folded}%"] * 3)
    if it_only:
        where.append("g.it_status IN ('technology','it_department')")
    if city:
        if city_is_unknown:
            where.append("(cardinality(g.provinces)=0 AND COALESCE(j.n,0)=0)")
        else:
            where.append("(%s = ANY(g.provinces) OR COALESCE(j.n,0) > 0)")
            params.append(city)
    if hiring:
        where.append("COALESCE(j.n, 0) > 0")
    selected = [f for f in (missing_fields or "").split(",") if f]
    if selected:
        cols = {"size": "size_raw", "industry": "industry", "website": "website",
                "address": "address", "description": "description"}
        conds = [f"(COALESCE(LOWER(TRIM(g.{cols[f]})), '') IN {_CO_EMPTY})"
                 for f in selected if f in cols]
        joiner = " AND " if missing_mode == "all" else " OR "
        if conds:
            where.append("(" + joiner.join(conds) + ")")
    return " AND ".join(where), params


@app.get("/api/companies")
def api_companies(q="", source="", bucket="", hiring: int = 0,
                  it_only: int = 0, city="",
                  missing_fields="", missing_mode="all",
                  limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    where, params = _company_where(q, source, bucket, hiring, it_only, city,
                                   missing_fields, missing_mode,
                                   city_is_unknown=city == "__unknown__")
    ctes, cparams = _company_jobs_cte(city)
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(ctes + f"""SELECT g.*, COALESCE(j.n, 0) job_count,
                           count(*) OVER() AS total_count
                    FROM company_groups g
                    LEFT JOIN j ON j.company_key=g.company_key
                    WHERE {where}
                    ORDER BY job_count DESC, g.name
                    LIMIT %s OFFSET %s""",
                        cparams + params + [limit, offset])
            rows = cur.fetchall()
            total = rows[0]["total_count"] if rows else 0
            if not rows and offset:
                cur.execute(ctes + f" SELECT count(*) FROM company_groups g"
                            f" LEFT JOIN j ON j.company_key=g.company_key"
                            f" WHERE {where}", cparams + params)
                total = cur.fetchone()["count"]
            companies = [_company_row(r) for r in rows]
            _attach_hiring_roles(cur, companies, city)
        return JSONResponse({"total": total, "companies": companies,
                             "count_semantics": "canonical company groups; source profiles merged"})
    finally:
        conn.close()


def _company_row(r):
    out = rowjson(r)
    out.pop("total_count", None)
    out["company"] = out.get("name")
    out["company_slug"] = out.get("slug")
    out["fetched_at"] = out.get("built_at")
    out["sources"] = out.get("sources") or []
    out["provinces"] = out.get("provinces") or []
    out["source"] = out["sources"][0] if out["sources"] else ""
    out["is_hiring"] = int((out.get("job_count") or 0) > 0)
    out.setdefault("hiring_roles", [])
    out.setdefault("hiring_role_tags", [])
    return out


def _attach_hiring_roles(cur, companies, city=""):
    if not companies:
        return
    keys = [c["company_key"] for c in companies]
    city_sql = ""
    params = [keys]
    if city == "__unknown__":
        city_sql = " AND cardinality(provinces)=0"
    elif city:
        city_sql = " AND %s = ANY(provinces)"
        params.append(city)
    cur.execute("SELECT company_key, category, roles FROM jobs"
                " WHERE effective_status='open' AND is_it=1"
                " AND company_key = ANY(%s)" + city_sql, params)
    by_key = {}
    for row in cur.fetchall():
        by_key.setdefault(row["company_key"], []).append(row)
    for c in companies:
        cats = {}
        tags = set()
        for row in by_key.get(c["company_key"], []):
            category = row.get("category")
            if category:
                cats[category] = cats.get(category, 0) + 1
            tags.update(x for x in (row.get("roles") or []) if x in ROLE_SLUGS)
        c["hiring_roles"] = [{"name": k, "n": v} for k, v in
                             sorted(cats.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
        c["hiring_role_tags"] = sorted(tags)


@app.get("/api/company-stats")
def api_company_stats(q="", source="", bucket="", hiring: int = 0,
                      it_only: int = 0, city="",
                      missing_fields="", missing_mode="all"):
    where, params = _company_where(q, source, bucket, hiring, it_only, city,
                                   missing_fields, missing_mode,
                                   city_is_unknown=city == "__unknown__")
    ctes, cparams = _company_jobs_cte(city)
    conn = db()
    try:
        with conn.cursor() as cur:
            base = (" FROM company_groups g"
                    " LEFT JOIN j ON j.company_key=g.company_key"
                    f" WHERE {where}")
            missing = {f: col for f, col in (("size", "size_raw"),
                                              ("industry", "industry"),
                                              ("website", "website"),
                                              ("address", "address"),
                                              ("description", "description"))}
            missing_cols = ", ".join(
                f"count(*) FILTER (WHERE COALESCE(LOWER(TRIM(g.{col})), '')"
                f" IN {_CO_EMPTY}) AS missing_{f}"
                for f, col in missing.items())
            cur.execute(ctes + f"SELECT count(*) total,"
                        " count(*) FILTER (WHERE COALESCE(bucket,'')<>'') enriched,"
                        " count(*) FILTER (WHERE COALESCE(website,'') NOT IN " + _CO_EMPTY + ") websites,"
                        " count(*) FILTER (WHERE COALESCE(address,'') NOT IN " + _CO_EMPTY + ") addresses,"
                        " count(*) FILTER (WHERE it_status!='unknown') it_profiles,"
                        " count(*) FILTER (WHERE COALESCE(j.n, 0) > 0) hiring,"
                        + missing_cols + base,
                        cparams + params)
            result = dict(cur.fetchone())
            result["missing_counts"] = {f: result.pop(f"missing_{f}") for f in missing}
            where_b, params_b = _company_where(
                q, source, "", hiring, it_only, city, missing_fields, missing_mode,
                city_is_unknown=city == "__unknown__")
            cur.execute(ctes + " SELECT g.bucket, count(*) n FROM company_groups g"
                        " LEFT JOIN j ON j.company_key=g.company_key"
                        f" WHERE {where_b} AND COALESCE(g.bucket,'')<>'' GROUP BY 1",
                        cparams + params_b)
            result["buckets"] = [dict(r) for r in cur.fetchall()]
            cur.execute(ctes + " SELECT d.source, count(*) n,"
                        " count(*) FILTER (WHERE d.enriched_at IS NOT NULL) checked"
                        " FROM company_directory d"
                        " JOIN company_groups g ON g.company_key=d.company_key"
                        " LEFT JOIN j ON j.company_key=g.company_key"
                        f" WHERE {where} GROUP BY 1", cparams + params)
            result["by_source"] = [dict(r) for r in cur.fetchall()]
        return JSONResponse(result)
    finally:
        conn.close()


@app.get("/api/companies/export")
def export_companies(q="", source="", bucket="", hiring: int = 0,
                     it_only: int = 0, city="",
                     missing_fields="", missing_mode="all"):
    where, params = _company_where(q, source, bucket, hiring, it_only, city,
                                   missing_fields, missing_mode,
                                   city_is_unknown=city == "__unknown__")
    ctes, cparams = _company_jobs_cte(city)
    conn = db()
    fields = ["company_key", "name", "sources", "detail_url", "website",
              "address", "industry", "size_raw", "size_min", "size_max",
              "num_employees", "bucket", "description", "company_type", "country",
              "working_days", "overtime", "tech_stack", "public_links",
              "it_status", "it_evidence", "profile_count", "completeness", "built_at"]

    def generate():
        try:
            with conn.cursor() as cur:
                cur.execute(ctes + f" SELECT {','.join('g.'+f for f in fields)}"
                            f" FROM company_groups g"
                            f" LEFT JOIN j ON j.company_key=g.company_key"
                            f" WHERE {where} ORDER BY g.name LIMIT 50000",
                            cparams + params)
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(fields)
                yield "\ufeff" + buf.getvalue()
                for row in cur.fetchall():
                    buf.seek(0)
                    buf.truncate(0)
                    w.writerow([("'"+v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else
                                 json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                                for v in dict(row).values()])
                    yield buf.getvalue()
        finally:
            conn.close()

    return StreamingResponse(generate(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="companies.csv"'})
