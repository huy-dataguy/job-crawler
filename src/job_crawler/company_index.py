"""Canonical company identity and the company serving index.

Every job and every company profile gets one deterministic `company_key`. The
key is derived from the company name (legal suffixes removed, accents folded),
so the same employer harvested from ITviec, TopCV and TopDev collapses into one
company group instead of three unrelated rows.

`company_groups` is rebuilt from `company_directory`; job counts are never
stored there, because open/closed status is time-dependent. Serving joins the
group to live jobs by `company_key`, which makes the company card, the company
size filter and the "view jobs" list use exactly the same identity.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime
from urllib.parse import urlsplit

from . import locations
from .company_enrich import BUCKET_LABELS, bucket_for, parse_size_range

_LEGAL_RE = re.compile(
    r"\b(?:cong ty|co phan|tnhh|mtv|jsc|cty|cp|tap doan|group|corporation|"
    r"corp|company|limited|ltd|inc|viet nam|vietnam)\b"
)

_GROUP_SCHEMA = """
CREATE TABLE IF NOT EXISTS harvest_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS company_groups (
  company_key   TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  name_folded   TEXT,
  slug          TEXT,
  detail_url    TEXT,
  website       TEXT,
  address       TEXT,
  industry      TEXT,
  size_raw      TEXT,
  size_min      INTEGER,
  size_max      INTEGER,
  num_employees TEXT,
  bucket        TEXT,
  it_status     TEXT NOT NULL DEFAULT 'unknown',
  it_evidence   TEXT,
  description   TEXT,
  company_type  TEXT,
  country       TEXT,
  working_days  TEXT,
  overtime      TEXT,
  tech_stack    TEXT,
  public_links  TEXT,
  logo_url      TEXT,
  sources       TEXT NOT NULL DEFAULT '[]',
  profile_count INTEGER NOT NULL DEFAULT 0,
  provinces     TEXT NOT NULL DEFAULT '[]',
  completeness  INTEGER NOT NULL DEFAULT 0,
  built_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_company_groups_bucket ON company_groups(bucket);
CREATE INDEX IF NOT EXISTS idx_company_groups_name ON company_groups(name_folded);
"""


def fold(text: str | None) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return " ".join(re.findall(r"[a-z0-9]+", text))


def company_key(name: str | None, slug: str | None = None) -> str:
    key = _LEGAL_RE.sub(" ", fold(name))
    key = " ".join(key.split())
    if not key:
        key = fold(slug)
    return (key or "unknown")[:160]


def normalize_url(url: str | None) -> str:
    if not url:
        return ""
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/")
    return f"{parts.scheme.lower()}://{(parts.hostname or '').lower()}{path}"


def slug_from_url(url: str | None, source: str = "") -> str:
    match = re.search(r"/(?:companies|cong-ty)/([^?#]+?)(?:\.html)?(?:[?#]|$)",
                      url or "")
    if not match:
        return ""
    slug = match.group(1)
    if source == "topcv":
        topcv = re.match(r"(.+)/(\d+)$", slug)
        if topcv:
            slug = topcv.group(1)
    return slug


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _columns(conn, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def ensure_schema(conn) -> None:
    """Additive, idempotent schema used by migration and pipeline."""
    if "company_key" not in _columns(conn, "company_directory"):
        conn.execute("ALTER TABLE company_directory ADD COLUMN company_key TEXT")
    if "company_key" not in _columns(conn, "jobs"):
        conn.execute("ALTER TABLE jobs ADD COLUMN company_key TEXT")
    conn.executescript(_GROUP_SCHEMA)
    if "detail_url" not in _columns(conn, "company_groups"):
        conn.execute("ALTER TABLE company_groups ADD COLUMN detail_url TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_company_key"
                 " ON jobs(company_key, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_company_dir_key"
                 " ON company_directory(company_key)")


def normalize_buckets(conn) -> int:
    """Empty/legacy buckets become NULL; recover a bucket when size data exists."""
    rows = conn.execute(
        "SELECT rowid, size_raw, size_min, size_max, bucket FROM company_directory"
        " WHERE bucket=''"
        " OR (bucket IS NULL AND (size_min IS NOT NULL OR size_max IS NOT NULL"
        "     OR COALESCE(size_raw,'')<>''))"
        " OR (bucket IS NOT NULL AND bucket NOT IN ("
        + ",".join("?" * len(BUCKET_LABELS)) + "))",
        list(BUCKET_LABELS)).fetchall()
    changed = 0
    for row in rows:
        lo, hi = row["size_min"], row["size_max"]
        if lo is None and hi is None:
            lo, hi = parse_size_range(row["size_raw"] or "")
        bucket = bucket_for(lo, hi) if (lo is not None or hi is not None) else None
        if bucket == "unknown":
            bucket = None
        # Junk/empty size text cannot ever yield a bucket — clear it once so the
        # next rebuild does not re-scan the same rows forever.
        raw = row["size_raw"]
        if bucket is None and lo is None and hi is None:
            raw = None
        conn.execute(
            "UPDATE company_directory SET bucket=?, size_min=?, size_max=?, size_raw=?"
            " WHERE rowid=?", (bucket, lo, hi, raw, row["rowid"]))
        changed += 1
    return changed


def assign_profile_keys(conn) -> int:
    changed = 0
    for row in conn.execute(
            "SELECT rowid, source, slug, name, company_key FROM company_directory"):
        key = company_key(row["name"], row["slug"])
        if row["company_key"] != key:
            conn.execute("UPDATE company_directory SET company_key=? WHERE rowid=?",
                         (key, row["rowid"]))
            changed += 1
    return changed


def mark_dirty(conn) -> None:
    """Flag that the materialized company_groups must be rebuilt."""
    conn.execute(
        "INSERT INTO harvest_meta(key,value) VALUES ('company_groups_dirty',?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_now(),))


def _ensure_stub(conn, source: str, company: str, company_url: str | None) -> str:
    key = company_key(company, slug_from_url(company_url, source))
    slug = slug_from_url(company_url, source)
    if not slug:
        slug = "job-" + (re.sub(r"[^a-z0-9]+", "-", key).strip("-")[:80] or "unknown")
    slug = slug[:160]
    row = conn.execute(
        "SELECT slug, name, company_key FROM company_directory"
        " WHERE source=? AND slug=?", (source, slug)).fetchone()
    if row and fold(row["name"]) != fold(company):
        suffix = hashlib.sha1((company or "").encode("utf-8")).hexdigest()[:6]
        slug = f"{slug}-{suffix}"[:160]
        row = conn.execute(
            "SELECT slug, name, company_key FROM company_directory"
            " WHERE source=? AND slug=?", (source, slug)).fetchone()
    if row:
        if row["company_key"] != key:
            conn.execute("UPDATE company_directory SET company_key=?"
                         " WHERE source=? AND slug=?", (key, source, slug))
        return key
    ts = _now()
    conn.execute(
        "INSERT INTO company_directory (source, slug, name, name_exact, detail_url,"
        " company_key, is_hiring, first_seen_at, last_seen_at)"
        " VALUES (?,?,?,1,?,?,1,?,?)",
        (source, slug, company or key, company_url, key, ts, ts))
    mark_dirty(conn)
    return key


def link_jobs(conn) -> dict:
    """Resolve every job to one company profile/key, creating stubs if needed."""
    by_url: dict[tuple[str, str], str] = {}
    by_exact: dict[tuple[str, str], str] = {}
    by_name: dict[tuple[str, str], str] = {}
    for row in conn.execute(
            "SELECT source, slug, name, company_key, detail_url FROM company_directory"
            " WHERE company_key IS NOT NULL"):
        key = row["company_key"]
        if row["detail_url"]:
            by_url[(row["source"], normalize_url(row["detail_url"]))] = key
        if row["name"]:
            by_exact[(row["source"], row["name"])] = key
            by_name[(row["source"], company_key(row["name"], row["slug"]))] = key

    linked = created = 0
    for row in conn.execute(
            "SELECT rowid, source, source_id, company, company_url, company_key"
            " FROM jobs").fetchall():
        source = row["source"]
        company = row["company"] or ""
        key = by_url.get((source, normalize_url(row["company_url"])))
        if not key and company:
            key = by_exact.get((source, company))
        if not key and company:
            key = by_name.get((source, company_key(company)))
        if not key:
            key = _ensure_stub(conn, source, company, row["company_url"])
            created += 1
            if row["company_url"]:
                by_url[(source, normalize_url(row["company_url"]))] = key
            if company:
                by_exact[(source, company)] = key
                by_name[(source, company_key(company))] = key
        if row["company_key"] != key:
            conn.execute("UPDATE jobs SET company_key=? WHERE rowid=?",
                         (key, row["rowid"]))
            linked += 1
    return {"linked": linked, "stubs_created": created}


def _pick_latest(current: dict, row, field: str) -> dict:
    """Choose a non-empty profile value, newest enrichment wins."""
    value = row[field]
    if value in (None, "", "[]"):
        return current
    stamp = row["enriched_at"] or ""
    if current.get("value") in (None, "", "[]") or stamp > current.get("stamp", ""):
        return {"value": value, "stamp": stamp}
    return current


def _pick_size(current: dict, row) -> dict:
    bucket = row["bucket"]
    if bucket not in BUCKET_LABELS:
        return current
    stamp = row["enriched_at"] or ""
    rank = (stamp, 1 if row["name_exact"] else 0, row["size_min"] or 0)
    if current.get("rank", ("", 0, -1)) < rank:
        return {"rank": rank, "size_raw": row["size_raw"], "bucket": bucket,
                "size_min": row["size_min"], "size_max": row["size_max"],
                "num_employees": row["num_employees"]}
    return current


def _pick_status(current: dict, row) -> dict:
    priority = {"technology": 2, "it_department": 1}.get(row["it_status"] or "", 0)
    if priority > current.get("priority", -1):
        return {"priority": priority, "it_status": row["it_status"] or "unknown",
                "it_evidence": row["it_evidence"]}
    return current


def _pick_name(current: dict, row) -> dict:
    name = (row["name"] or "").strip()
    if not name:
        return current
    rank = (0 if row["name_exact"] else 1, len(name), name.lower())
    if current.get("rank", (9, 10**9, "")) > rank:
        return {"rank": rank, "name": name, "slug": row["slug"],
                "detail_url": row["detail_url"]}
    return current


def rebuild_groups(conn) -> int:
    """Materialize one row per canonical company from all source profiles."""
    groups: dict[str, dict] = {}
    for row in conn.execute("SELECT * FROM company_directory"):
        key = row["company_key"] or company_key(row["name"], row["slug"])
        group = groups.setdefault(key, {
            "company_key": key,
            "name": {"rank": (9, 10**9, "")},
            "size": {},
            "status": {},
            "fields": {},
            "sources": set(),
            "provinces": set(),
            "profiles": 0,
            "name_exact": False,
        })
        group["profiles"] += 1
        group["sources"].add(row["source"])
        group["name"] = _pick_name(group["name"], row)
        group["size"] = _pick_size(group["size"], row)
        group["status"] = _pick_status(group["status"], row)
        group["name_exact"] = group["name_exact"] or bool(row["name_exact"])
        for field in ("website", "address", "industry", "description",
                      "company_type", "country", "working_days", "overtime",
                      "tech_stack", "public_links", "logo_url"):
            group["fields"][field] = _pick_latest(
                group["fields"].get(field, {}), row, field)
        group["provinces"].update(locations.provinces(row["address"], True))

    built_at = _now()
    rows = []
    for key, group in groups.items():
        name = group["name"].get("name") or key
        fields = {field: value.get("value") for field, value in group["fields"].items()}
        tech_stack = fields.get("tech_stack") or "[]"
        public_links = fields.get("public_links") or "[]"
        try:
            if not isinstance(json.loads(tech_stack), list):
                tech_stack = "[]"
        except (TypeError, ValueError):
            tech_stack = "[]"
        try:
            if not isinstance(json.loads(public_links), list):
                public_links = "[]"
        except (TypeError, ValueError):
            public_links = "[]"
        size = group["size"]
        present = sum(bool(v) for v in (
            group["name_exact"], fields.get("website"), fields.get("address"),
            fields.get("industry"), size.get("size_raw"),
            fields.get("description"), fields.get("company_type"),
            fields.get("country"), fields.get("working_days"), tech_stack != "[]"))
        rows.append((
            key, name, fold(name), group["name"].get("slug"),
            group["name"].get("detail_url"),
            fields.get("website"), fields.get("address"), fields.get("industry"),
            size.get("size_raw"), size.get("size_min"), size.get("size_max"),
            size.get("num_employees"), size.get("bucket"),
            group["status"].get("it_status", "unknown"),
            group["status"].get("it_evidence"), fields.get("description"),
            fields.get("company_type"), fields.get("country"),
            fields.get("working_days"), fields.get("overtime"),
            tech_stack, public_links, fields.get("logo_url"),
            json.dumps(sorted(group["sources"]), ensure_ascii=False),
            group["profiles"],
            json.dumps(sorted(group["provinces"]), ensure_ascii=False),
            round(present / 10 * 100), built_at,
        ))
    conn.execute("DELETE FROM company_groups")
    conn.executemany(
        "INSERT INTO company_groups (company_key, name, name_folded, slug, detail_url,"
        " website, address, industry, size_raw, size_min, size_max, num_employees,"
        " bucket, it_status, it_evidence, description, company_type, country,"
        " working_days, overtime, tech_stack, public_links, logo_url, sources,"
        " profile_count, provinces, completeness, built_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def maybe_rebuild_groups(conn, *, min_interval_seconds: int = 900) -> bool:
    """Rebuild groups only when data changed and at most once per interval.

    `run_source` runs every ~15 minutes; rebuilding 60k groups on each run would
    take the SQLite writer lock far too long. New profiles/stubs set a dirty
    flag, so the next run after the interval refreshes the serving index.
    """
    ensure_schema(conn)
    dirty = conn.execute(
        "SELECT 1 FROM harvest_meta WHERE key='company_groups_dirty'").fetchone()
    empty = not conn.execute("SELECT 1 FROM company_groups LIMIT 1").fetchone()
    if not dirty and not empty:
        return False
    if not empty:
        row = conn.execute(
            "SELECT value FROM harvest_meta WHERE key='company_groups_rebuilt_at'"
        ).fetchone()
        if row:
            try:
                age = (datetime.now().astimezone()
                       - datetime.fromisoformat(row[0])).total_seconds()
                if age < min_interval_seconds:
                    return False
            except (TypeError, ValueError):
                pass
    rebuild_groups(conn)
    conn.execute(
        "INSERT INTO harvest_meta(key,value) VALUES ('company_groups_rebuilt_at',?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_now(),))
    conn.execute("DELETE FROM harvest_meta WHERE key='company_groups_dirty'")
    conn.commit()
    return True


def refresh_hiring_flags(conn, source: str, seen_slugs=None) -> None:
    """Profile hiring flags derive from the same keyed job relation."""
    from .details import open_condition
    conn.execute("UPDATE company_directory SET is_hiring=0 WHERE source=?", (source,))
    conn.execute(
        "UPDATE company_directory SET is_hiring=1 WHERE source=? AND EXISTS ("
        " SELECT 1 FROM jobs WHERE jobs.source=company_directory.source"
        " AND jobs.company_key=company_directory.company_key AND "
        + open_condition() + ")", (source,))


def rebuild(conn) -> dict:
    """Full rebuild: identity, job links, groups and hiring flags."""
    ensure_schema(conn)
    buckets = normalize_buckets(conn)
    profiles = assign_profile_keys(conn)
    links = link_jobs(conn)
    groups = rebuild_groups(conn)
    conn.execute(
        "INSERT INTO harvest_meta(key,value) VALUES ('company_groups_rebuilt_at',?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_now(),))
    conn.execute("DELETE FROM harvest_meta WHERE key='company_groups_dirty'")
    for source in ("itviec", "topcv", "topdev"):
        refresh_hiring_flags(conn, source)
    conn.commit()
    return {"buckets_fixed": buckets, "profiles_rekeyed": profiles,
            "jobs_linked": links["linked"], "stubs_created": links["stubs_created"],
            "company_groups": groups}


def ensure_ready(conn) -> None:
    """Cheap guard so a read API never serves half-linked company data."""
    ensure_schema(conn)
    stale = conn.execute(
        "SELECT 1 FROM jobs WHERE company_key IS NULL LIMIT 1").fetchone()
    if not stale:
        stale = conn.execute(
            "SELECT 1 FROM company_directory WHERE company_key IS NULL LIMIT 1"
        ).fetchone()
    if not stale:
        stale = not conn.execute("SELECT 1 FROM company_groups LIMIT 1").fetchone()
    if stale:
        rebuild(conn)
