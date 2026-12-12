"""Sync SQLite local → Neon Postgres cho bản production trên Vercel.

Chiến lược:
- PRECOMPUTE lúc sync: open_condition (SQL SQLite julianday), provinces
  (locations.py), roles (roles.py), search text — để API Postgres chỉ việc
  lọc bằng GIN/btree index, không phải port hàm Python sang SQL.
- Incremental: jobs upsert toàn bộ (≈4.5k dòng, rẻ); companies/marks/runs theo
  mốc thời gian. `--full` đẩy lại tất cả (lần đầu / sửa schema).
- Lưu ý: marks KHÔNG đẩy trong chế độ incremental — production marks (sao,
  apply từ điện thoại) là chân lý trên cloud; chỉ đẩy khi --full lần đầu.
- Bảo mật: Neon không expose PostgREST/anon key ra browser. API FastAPI là
  client duy nhất và enforce JWT ở `api/index.py`; vì vậy không cần RLS.
- Dùng `DATABASE_URL_UNPOOLED` (direct) cho DDL/upsert hàng loạt. Pooled
  `DATABASE_URL` (PgBouncer transaction mode) không hợp cho CREATE INDEX /
  session state.

Chạy: .venv/bin/python scripts/sync_neon.py [--full]
Cấu hình: DATABASE_URL_UNPOOLED (hoặc DATABASE_URL) trong .env / env.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

import psycopg2
import psycopg2.extras

from job_crawler import config, locations, roles

STATE_PATH = REPO / "data" / "neon_sync_state.json"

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

SEARCH_INDEXES = f"""
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX IF NOT EXISTS idx_pc_name_fold_trgm ON company_directory
  USING gin ((translate(lower(COALESCE(name, '')), '{_FOLD_FROM}', '{_FOLD_TO}')) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_pc_slug_fold_trgm ON company_directory
  USING gin ((translate(lower(COALESCE(slug, '')), '{_FOLD_FROM}', '{_FOLD_TO}')) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_pc_industry_fold_trgm ON company_directory
  USING gin ((translate(lower(COALESCE(industry, '')), '{_FOLD_FROM}', '{_FOLD_TO}')) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_pcg_name_fold_trgm ON company_groups
  USING gin (name_folded gin_trgm_ops);
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  source text NOT NULL, source_id text NOT NULL,
  title text, company text, url text, city text, salary text,
  experience text, exp_min real, category text,
  tags jsonb, skills jsonb, is_it int, level text,
  salary_min real, salary_max real, posted_text text,
  posted_at timestamptz, relevance int, matched jsonb,
  first_seen_at timestamptz, last_seen_at timestamptz, is_new int,
  status text, status_reason text, valid_through timestamptz,
  date_source text, detail_checked_at timestamptz, work_mode text,
  employment_type text, company_url text, company_key text,
  description text, requirements text, benefits text, application_url text,
  effective_open boolean, effective_status text,
  provinces text[], roles text[], search text,
  PRIMARY KEY (source, source_id)
);
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS company_key text;
CREATE INDEX IF NOT EXISTS idx_pj_posted ON jobs (posted_at DESC);
CREATE INDEX IF NOT EXISTS idx_pj_company_key ON jobs (company_key, effective_status);
CREATE INDEX IF NOT EXISTS idx_pj_roles ON jobs USING GIN (roles);
CREATE INDEX IF NOT EXISTS idx_pj_provinces ON jobs USING GIN (provinces);
CREATE INDEX IF NOT EXISTS idx_pj_status ON jobs (effective_status, date_source);
CREATE INDEX IF NOT EXISTS idx_pj_company ON jobs (source, company);
CREATE INDEX IF NOT EXISTS idx_pj_company_url ON jobs (source, company_url);
CREATE TABLE IF NOT EXISTS job_marks (
  source text NOT NULL, source_id text NOT NULL,
  viewed int NOT NULL DEFAULT 0, hidden int NOT NULL DEFAULT 0,
  applied int NOT NULL DEFAULT 0, starred int NOT NULL DEFAULT 0,
  marked_at timestamptz,
  PRIMARY KEY (source, source_id)
);
CREATE TABLE IF NOT EXISTS company_directory (
  source text NOT NULL, slug text NOT NULL,
  name text, name_exact text, detail_url text, website text, address text,
  industry text, size_raw text, size_min int, size_max int,
  num_employees text, bucket text, company_type text, country text,
  working_days text, overtime text, tech_stack jsonb, public_links jsonb,
  description text, it_status text, it_evidence text,
  enrichment_error text, enriched_at timestamptz, company_key text,
  provinces text[], completeness int,
  PRIMARY KEY (source, slug)
);
ALTER TABLE company_directory ADD COLUMN IF NOT EXISTS company_key text;
CREATE INDEX IF NOT EXISTS idx_pc_name ON company_directory (source, name);
CREATE INDEX IF NOT EXISTS idx_pc_url ON company_directory (source, detail_url);
CREATE INDEX IF NOT EXISTS idx_pc_bucket ON company_directory (bucket);
CREATE INDEX IF NOT EXISTS idx_pc_key ON company_directory (company_key);
CREATE TABLE IF NOT EXISTS company_groups (
  company_key text PRIMARY KEY,
  name text, name_folded text, slug text, detail_url text,
  website text, address text, industry text,
  size_raw text, size_min int, size_max int, num_employees text, bucket text,
  it_status text, it_evidence text, description text, company_type text,
  country text, working_days text, overtime text,
  tech_stack jsonb, public_links jsonb, logo_url text,
  sources text[], profile_count int, provinces text[], completeness int,
  built_at timestamptz
);
ALTER TABLE company_groups ADD COLUMN IF NOT EXISTS detail_url text;
CREATE INDEX IF NOT EXISTS idx_pcg_bucket ON company_groups (bucket);
CREATE INDEX IF NOT EXISTS idx_pcg_name ON company_groups (name_folded);
CREATE TABLE IF NOT EXISTS crawl_runs (
  id bigint PRIMARY KEY, source text, started_at timestamptz,
  finished_at timestamptz, status text, pages int, found int,
  new_count int, updated_count int, note text
);
"""

JOB_COLS = [
    "source", "source_id", "title", "company", "url", "city", "salary",
    "experience", "exp_min", "category", "tags", "skills", "is_it", "level",
    "salary_min", "salary_max", "posted_text", "posted_at", "relevance",
    "matched", "first_seen_at", "last_seen_at", "is_new", "status",
    "status_reason", "valid_through", "date_source", "detail_checked_at",
    "work_mode", "employment_type", "company_url", "company_key", "description",
    "requirements", "benefits", "application_url", "effective_open",
    "effective_status", "provinces", "roles", "search",
]

CO_COLS = [
    "source", "slug", "name", "name_exact", "detail_url", "website",
    "address", "industry", "size_raw", "size_min", "size_max",
    "num_employees", "bucket", "company_type", "country", "working_days",
    "overtime", "tech_stack", "public_links", "description", "it_status",
    "it_evidence", "enrichment_error", "enriched_at", "company_key",
    "provinces", "completeness",
]

GROUP_COLS = [
    "company_key", "name", "name_folded", "slug", "detail_url", "website",
    "address", "industry", "size_raw", "size_min", "size_max", "num_employees",
    "bucket", "it_status", "it_evidence", "description", "company_type",
    "country", "working_days", "overtime", "tech_stack", "public_links",
    "logo_url", "sources", "profile_count", "provinces", "completeness",
    "built_at",
]

_TS_COLS = {"posted_at", "valid_through", "detail_checked_at", "first_seen_at",
            "last_seen_at", "enriched_at", "marked_at", "started_at",
            "finished_at", "built_at"}


def _ts(v):
    if v is None:
        return None
    try:
        return datetime.fromisoformat(v)
    except ValueError:
        return None


def _jlist(v):
    if not v:
        return []
    try:
        out = json.loads(v)
        return out if isinstance(out, list) else []
    except (TypeError, ValueError):
        return []


def effective_status(row, now):
    """Port details.open_condition() + CASE effective_status sang Python."""
    checked = _ts(row["detail_checked_at"])
    valid_through = _ts(row["valid_through"])
    open_ = (row["status"] == "open" and checked is not None
             and now - checked <= timedelta(hours=config.OPEN_CHECK_HOURS)
             and (valid_through is None or valid_through >= now))
    if open_:
        return True, "open"
    closed = row["status"] == "closed" or (valid_through is not None and valid_through < now)
    return False, ("closed" if closed else "unknown")


def build_job(row, now):
    tags, skills = _jlist(row["tags"]), _jlist(row["skills"])
    open_, status_ = effective_status(row, now)
    provs = sorted(locations.provinces(row["city"], False))
    role_slugs = [s for s in roles.names() if roles.matches(s, row["title"], row["category"])]
    search = " ".join(filter(None, [
        row["title"] or "", row["company"] or "", row["category"] or "",
        *[str(t) for t in tags], *[str(s) for s in skills]])).lower()
    out = {c: row[c] for c in JOB_COLS if c in row.keys()}
    out.update({
        "tags": json.dumps(tags, ensure_ascii=False),
        "skills": json.dumps(skills, ensure_ascii=False),
        "matched": row["matched"] or "[]",
        "provinces": provs,
        "roles": role_slugs,
        "search": search,
        "effective_open": open_,
        "effective_status": status_,
        "exp_min": row["exp_min"],
    })
    for c in _TS_COLS & set(out):
        out[c] = _ts(out[c])
    return out


def build_company(row):
    row = dict(row)
    provs = sorted(locations.provinces(row.get("address"), True))
    present = sum(bool(row.get(k)) for k in (
        "name_exact", "website", "address", "industry", "size_raw",
        "description", "company_type", "country", "working_days", "tech_stack"))
    out = {c: row[c] for c in CO_COLS if c in row.keys()}
    out.update({
        "tech_stack": row["tech_stack"] or "[]",
        "public_links": row["public_links"] or "[]",
        "provinces": provs,
        "completeness": round(present / 10 * 100),
        "size_min": row["size_min"], "size_max": row["size_max"],
    })
    for c in _TS_COLS & set(out):
        out[c] = _ts(out[c])
    return out


def build_group(row):
    row = dict(row)
    out = {c: row.get(c) for c in GROUP_COLS}
    out["sources"] = _jlist(row.get("sources"))
    out["provinces"] = _jlist(row.get("provinces"))
    out["tech_stack"] = row.get("tech_stack") or "[]"
    out["public_links"] = row.get("public_links") or "[]"
    for c in _TS_COLS & set(out):
        out[c] = _ts(out[c])
    return out


def upsert(pg, table, cols, rows, conflict: tuple[str, ...], page=500):
    if not rows:
        return 0
    update_cols = [c for c in cols if c not in conflict]
    tmpl = (f"INSERT INTO {table} ({','.join(cols)}) VALUES %s "
            f"ON CONFLICT ({','.join(conflict)}) DO UPDATE SET "
            + ",".join(f"{c}=EXCLUDED.{c}" for c in update_cols))
    with pg.cursor() as cur:
        for i in range(0, len(rows), page):
            psycopg2.extras.execute_values(
                cur, tmpl, rows[i:i + page], page_size=page, fetch=False)
    return len(rows)


def delete_missing_jobs(pg, jobs) -> int:
    """Xoá job trên cloud không còn trong SQLite (sau prune).

    Chỉ gọi khi `--reconcile` để tránh xoá nhầm khi máy mới có SQLite chưa đủ.
    """
    if not jobs:
        return 0
    pairs = [(j["source"], j["source_id"]) for j in jobs]
    with pg.cursor() as cur:
        cur.execute("CREATE TEMP TABLE jc_keep(source text, source_id text)"
                    " ON COMMIT DROP")
        for i in range(0, len(pairs), 1000):
            psycopg2.extras.execute_values(
                cur, "INSERT INTO jc_keep VALUES %s", pairs[i:i + 1000],
                page_size=1000)
        cur.execute("CREATE INDEX ON jc_keep(source, source_id)")
        cur.execute(
            "DELETE FROM jobs j WHERE NOT EXISTS ("
            " SELECT 1 FROM jc_keep k WHERE k.source=j.source"
            " AND k.source_id=j.source_id)")
        return cur.rowcount


def _connect(url: str, attempts: int = 3):
    """Neon compute có thể scale-to-zero; thử lại vài lần trước khi bỏ cuộc."""
    last: Exception | None = None
    for i in range(attempts):
        try:
            return psycopg2.connect(url, connect_timeout=30)
        except psycopg2.OperationalError as exc:
            last = exc
            if i < attempts - 1:
                time.sleep(2 ** i)
    raise last  # type: ignore[misc]


def main(full: bool = False, reconcile: bool = False):
    # DDL + bulk upsert phải dùng direct connection, không qua PgBouncer.
    db_url = (os.environ.get("DATABASE_URL_UNPOOLED")
              or os.environ.get("NEON_DATABASE_URL_UNPOOLED")
              or os.environ.get("DATABASE_URL"))
    if not db_url:
        raise SystemExit("Thiếu DATABASE_URL_UNPOOLED (hoặc DATABASE_URL) — xem .env")
    local = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    local.row_factory = sqlite3.Row
    pg = _connect(db_url)
    pg.autocommit = False
    now = datetime.now().astimezone()
    state = {}
    if STATE_PATH.exists():
        state = json.loads(STATE_PATH.read_text())
    try:
        with pg.cursor() as cur:
            # Lần sync đầu có thể lâu hơn 20s của API; tắt timeout cho transaction.
            cur.execute("SET statement_timeout=0")
            cur.execute(SCHEMA)
            if os.environ.get("SYNC_SEARCH_INDEXES", "1") == "1":
                cur.execute(SEARCH_INDEXES)
        pg.commit()

        jobs = [build_job(r, now) for r in local.execute("SELECT * FROM jobs")]
        upsert(pg, "jobs", JOB_COLS, [[j[c] for c in JOB_COLS] for j in jobs], ("source", "source_id"))
        n_jobs = len(jobs)
        deleted_jobs = delete_missing_jobs(pg, jobs) if reconcile else 0

        if full:
            marks = [{"source": r["source"], "source_id": r["source_id"],
                      "viewed": r["viewed"], "hidden": r["hidden"],
                      "applied": r["applied"], "starred": r["starred"],
                      "marked_at": _ts(r["marked_at"])}
                     for r in local.execute("SELECT * FROM job_marks")]
            upsert(pg, "job_marks",
                   ["source", "source_id", "viewed", "hidden", "applied",
                    "starred", "marked_at"],
                   [[m[c] for c in ("source", "source_id", "viewed", "hidden",
                                    "applied", "starred", "marked_at")] for m in marks],
                   ("source", "source_id"))
            n_marks = len(marks)
        else:
            n_marks = 0

        # company_key mới: nếu bản Postgres cũ còn NULL thì đẩy lại toàn bộ.
        needs_full_companies = full or not state.get("companies_since")
        if not needs_full_companies:
            with pg.cursor() as cur:
                cur.execute("SELECT 1 FROM company_directory"
                            " WHERE company_key IS NULL LIMIT 1")
                needs_full_companies = cur.fetchone() is not None
        since = state.get("companies_since")
        cond = ("" if needs_full_companies
                else "WHERE enriched_at > ? OR last_seen_at > ?")
        params = ([] if needs_full_companies else [since, since])
        companies = [build_company(r) for r in local.execute(
            f"SELECT * FROM company_directory {cond}", params)]
        upsert(pg, "company_directory", CO_COLS,
               [[c[c0] for c0 in CO_COLS] for c in companies], ("source", "slug"))

        if not local.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                             " AND name='company_groups'").fetchone():
            raise SystemExit("Thiếu company_groups local — chạy `job-crawler migrate`"
                             " hoặc `job-crawler reindex` trước khi sync.")
        groups_built_at = local.execute(
            "SELECT max(built_at) FROM company_groups").fetchone()[0]
        if full or groups_built_at != state.get("groups_built_at"):
            groups = [build_group(r) for r in local.execute("SELECT * FROM company_groups")]
            upsert(pg, "company_groups", GROUP_COLS,
                   [[g[c] for c in GROUP_COLS] for g in groups], ("company_key",))
        else:
            groups = []

        runs = [dict(r) | {"started_at": _ts(r["started_at"]),
                           "finished_at": _ts(r["finished_at"])}
                for r in local.execute("SELECT * FROM crawl_runs ORDER BY id DESC LIMIT 200")]
        upsert(pg, "crawl_runs",
               ["id", "source", "started_at", "finished_at", "status", "pages",
                "found", "new_count", "updated_count", "note"],
               [[r[c] for c in ("id", "source", "started_at", "finished_at",
                                "status", "pages", "found", "new_count",
                                "updated_count", "note")] for r in runs],
               ("id",))
        pg.commit()
        STATE_PATH.write_text(json.dumps({
            "last_sync": now.isoformat(timespec="seconds"),
            "companies_since": now.isoformat(timespec="seconds"),
            "groups_built_at": groups_built_at,
        }, ensure_ascii=False, indent=1))
        print(f"sync OK: jobs={n_jobs} deleted={deleted_jobs} "
              f"(+{n_marks} marks nếu full) "
              f"companies={len(companies)} groups={len(groups)} runs={len(runs)}")
    finally:
        local.close()
        pg.close()


if __name__ == "__main__":
    main(full="--full" in sys.argv, reconcile="--reconcile" in sys.argv)
