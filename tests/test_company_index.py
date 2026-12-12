import json
from datetime import datetime, timedelta

from dashboard import main as api
from job_crawler import companies_crawl as cc, company_index, store
from test_continuous import job


def _open(conn, source_ids):
    now = datetime.now().astimezone()
    for ident in source_ids:
        conn.execute(
            "UPDATE jobs SET status='open', detail_checked_at=?, posted_at=?,"
            " date_source='structured' WHERE source_id=?",
            (now.isoformat(), (now - timedelta(days=1)).isoformat(), ident))


def test_groups_merge_profiles_across_sources_and_job_count_matches_key(tmp_path, monkeypatch):
    path = tmp_path / "jobs.db"
    monkeypatch.setattr(api, "DB_PATH", path)
    conn = store.connect(path)
    cc.upsert_directory(
        conn, source="itviec", slug="fpt-software", name="FPT Software",
        detail_url="https://itviec.com/companies/fpt-software")
    cc.upsert_directory(
        conn, source="topcv", slug="fpt-software", name="CÔNG TY TNHH FPT SOFTWARE",
        detail_url="https://www.topcv.vn/cong-ty/fpt-software/1.html")
    conn.execute("UPDATE company_directory SET bucket='1000+', size_raw='1000+ employees',"
                 " enriched_at=? WHERE company_key='fpt software'",
                 (datetime.now().astimezone().isoformat(),))
    store.upsert_job(conn, job(source_id="a", company="FPT Software",
                               company_url="https://itviec.com/companies/fpt-software"))
    store.upsert_job(conn, job(source="topcv", source_id="b", company="CÔNG TY TNHH FPT SOFTWARE",
                               company_url="https://www.topcv.vn/cong-ty/fpt-software/1.html"))
    _open(conn, ["a", "b"])
    conn.commit()
    company_index.rebuild(conn)
    conn.close()

    companies = api.api_companies(limit=10, offset=0, hiring=1)
    assert companies["total"] == 1
    company = companies["companies"][0]
    assert company["company"] == "FPT Software"
    assert company["bucket"] == "1000+"
    assert company["job_count"] == 2
    assert company["sources"] == ["itviec", "topcv"]

    by_key = json.loads(api.api_jobs(limit=50, offset=0, company_key=company["company_key"],
                                     since_hours=0).body)
    assert by_key["total"] == company["job_count"]
    by_size = json.loads(api.api_jobs(limit=50, offset=0, company_size="1000+",
                                      since_hours=0).body)
    assert by_size["total"] == 2


def test_job_without_profile_gets_group_stub_with_unknown_size(tmp_path, monkeypatch):
    path = tmp_path / "jobs.db"
    monkeypatch.setattr(api, "DB_PATH", path)
    conn = store.connect(path)
    store.upsert_job(conn, job(source_id="lonely", company="Lonely Startup",
                               company_url=None))
    _open(conn, ["lonely"])
    conn.commit()
    company_index.rebuild(conn)
    key = conn.execute("SELECT company_key FROM jobs WHERE source_id='lonely'").fetchone()[0]
    assert key == "lonely startup"
    conn.close()

    companies = api.api_companies(limit=10, offset=0, hiring=1)
    assert companies["total"] == 1
    assert companies["companies"][0]["company"] == "Lonely Startup"
    assert companies["companies"][0]["bucket"] is None
    sized = json.loads(api.api_jobs(limit=50, offset=0, company_size="<50").body)
    assert sized["total"] == 0


def test_empty_bucket_is_not_counted_as_enriched(tmp_path, monkeypatch):
    path = tmp_path / "jobs.db"
    monkeypatch.setattr(api, "DB_PATH", path)
    conn = store.connect(path)
    cc.upsert_directory(conn, source="itviec", slug="no-size", name="No Size",
                        detail_url="https://itviec.com/companies/no-size")
    conn.execute("UPDATE company_directory SET bucket='' WHERE slug='no-size'")
    conn.commit()
    company_index.rebuild(conn)
    conn.close()

    stats = api.api_company_stats()
    assert stats["total"] == 1
    assert stats["enriched"] == 0
