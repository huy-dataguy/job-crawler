import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient, keepPreviousData } from "@tanstack/react-query";
import type { Filters, Job, MarkState, Meta } from "./api";
import {
  DEFAULT_FILTERS, apiGet, fetchLocations, fetchJobDetail, markJob,
} from "./api";
import { BUCKETS, BUCKET_COLOR } from "./company";
import SectionHead from "./SectionHead";
import { useT } from "./i18n";

const PAGE_SIZE = 100;
const SOURCES = ["", "itviec", "topcv", "topdev"];
const EXPERIENCE = [
  { v: "", label: "All" },
  { v: "0", label: "Fresher" },
  { v: "1", label: "≤1 year" },
  { v: "2", label: "≤2 years" },
  { v: "3", label: "≤3 years" },
  { v: "5", label: "≤5 years" },
];
const POSTED = [
  { v: 0, label: "Any time" },
  { v: 24, label: "24h" },
  { v: 72, label: "3 days" },
  { v: 168, label: "7 days" },
  { v: 336, label: "14 days" },
];
const DISCOVERED = [
  { v: "", label: "Any time" },
  { v: "today", label: "Today" },
  { v: "72", label: "3 days" },
  { v: "168", label: "7 days" },
];
const SORTS = [
  { v: "size", label: "Company size" },
  { v: "posted", label: "Newest posted" },
  { v: "discovered", label: "Recently discovered" },
  { v: "salary", label: "Highest salary" },
  { v: "company", label: "Company A–Z" },
];
const WORK_MODES = [
  { v: "", label: "All" },
  { v: "remote", label: "Remote" },
  { v: "hybrid", label: "Hybrid" },
  { v: "onsite", label: "Onsite" },
];
const MARKS: { v: MarkState; label: string }[] = [
  { v: "all", label: "All" },
  { v: "unseen", label: "To review" },
  { v: "starred", label: "★ Starred" },
  { v: "viewed", label: "Viewed" },
  { v: "applied", label: "Applied" },
  { v: "hidden", label: "Not OK" },
];

type JobPage = { total: number; jobs: Job[] };

export default function JobExplorer({ filters, setF }: {
  filters: Filters;
  setF: (f: Filters) => void;
}) {
  const t = useT();
  const qc = useQueryClient();
  const [query, setQuery] = useState(filters.q);
  const [advanced, setAdvanced] = useState(false);
  const [page, setPage] = useState(1);
  const [openKey, setOpenKey] = useState<string | null>(null);

  useEffect(() => { setQuery((cur) => (cur === filters.q ? cur : filters.q)); }, [filters.q]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (query !== filters.q) setF({ ...filters, q: query });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [query]);

  const filterKey = JSON.stringify(filters);
  useEffect(() => { setPage(1); setOpenKey(null); }, [filterKey]);

  const metaQ = useQuery({
    queryKey: ["job-explorer-meta"],
    queryFn: () => apiGet<Meta>("/api/meta?since_hours=0"),
    staleTime: 300_000,
  });
  const locationsQ = useQuery({
    queryKey: ["job-explorer-locations"],
    queryFn: fetchLocations,
    staleTime: 600_000,
  });

  const params = useMemo(() => {
    const p = new URLSearchParams({
      limit: String(PAGE_SIZE),
      offset: String((page - 1) * PAGE_SIZE),
      sort: filters.sort || "size",
      since_hours: String(filters.since_hours || 0),
      show_hidden: String(filters.show_hidden || 0),
      it_only: String(filters.it_only ?? 1),
    });
    if (filters.q.trim()) p.set("q", filters.q.trim());
    if (filters.city) p.set("city", filters.city);
    if (filters.company_key) p.set("company_key", filters.company_key);
    if (filters.company_size) p.set("company_size", filters.company_size);
    if (filters.source) p.set("source", filters.source);
    if (filters.exp) p.set("exp", filters.exp);
    if (filters.first_seen_today) p.set("first_seen_today", "1");
    else if (filters.first_seen_hours) p.set("first_seen_hours", String(filters.first_seen_hours));
    if (filters.level) p.set("level", filters.level);
    if (filters.category) p.set("category", filters.category);
    if (filters.work_mode) p.set("work_mode", filters.work_mode);
    if (filters.salary_min) p.set("salary_min", String(filters.salary_min));
    if (filters.mark && filters.mark !== "all") p.set("mark", filters.mark);
    return p;
  }, [filters, page]);

  const jobsQ = useQuery({
    queryKey: ["job-explorer", params.toString()],
    queryFn: () => apiGet<JobPage>(`/api/jobs?${params.toString()}`),
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  });

  const total = jobsQ.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const rows = jobsQ.data?.jobs ?? [];
  const discovered = filters.first_seen_today ? "today"
    : filters.first_seen_hours ? String(filters.first_seen_hours) : "";
  const activeFilters = [
    filters.q, filters.city, filters.company_key, filters.company_size,
    filters.source, filters.exp, filters.since_hours ? "1" : "",
    discovered, filters.level, filters.category, filters.work_mode,
    filters.salary_min ? "1" : "", filters.mark !== "all" ? "1" : "",
  ].filter(Boolean).length;
  const set = (patch: Partial<Filters>) => setF({ ...filters, ...patch });
  const setMark = (mark: MarkState) => set({
    mark, show_hidden: mark === "hidden" ? 1 : 0,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["job-explorer"] });
  const mark = async (j: Job, patch: { viewed?: number; applied?: number; starred?: number; hidden?: number }) => {
    await markJob(j.source, j.source_id, patch);
    refresh();
  };
  const apply = (j: Job) => {
    if (j.applied) { void mark(j, { applied: 0 }); return; }
    window.open(j.url, "_blank", "noopener,noreferrer");
    void mark(j, { applied: 1, viewed: 1 });
  };

  return (
    <div className="space-y-4">
      <SectionHead eyebrow={t("JOB PLATFORM")} title={<>Every open IT job, <em className="accent-italic">one workspace</em>.</>} />
      <p className="text-slate text-[15px] max-w-2xl -mt-1">
        {t("Search, filter and sort all open jobs from ITviec, TopCV and TopDev. Expand any row for the JD, then apply, star or hide it.")}
      </p>

      <div className="soft-card rounded-2xl p-3 flex gap-2 flex-wrap items-center">
        <div className="relative flex-1 min-w-[220px]">
          <span className="absolute left-3.5 top-1/2 -translate-y-1/2 text-faint text-sm" aria-hidden>⌕</span>
          <input value={query} onChange={(e) => setQuery(e.target.value)}
            placeholder={t("Search company, job title, skill…")}
            className="w-full bg-white border border-line rounded-full pl-9 pr-3 py-2 text-sm text-ink placeholder:text-faint focus:outline-none focus:border-peri" />
        </div>
        <select aria-label={t("Sort")} value={filters.sort} onChange={(e) => set({ sort: e.target.value })}
          className="bg-white border border-line rounded-full px-3.5 py-2 text-sm text-slate focus:outline-none focus:border-peri">
          {SORTS.map((o) => <option key={o.v} value={o.v}>{t("Sort:")} {t(o.label)}</option>)}
        </select>
        <button onClick={() => setAdvanced(!advanced)} aria-pressed={advanced}
          className={`px-3.5 py-2 rounded-full text-xs font-semibold border transition ${advanced ? "bg-peri-soft text-peri-deep border-peri/40" : "bg-white text-slate border-line hover:border-line-deep"}`}>
          {t("Filters")} {advanced ? "▴" : "▾"}
        </button>
        {activeFilters > 0 && (
          <button onClick={() => setF({ ...DEFAULT_FILTERS })} className="px-3 py-2 rounded-full text-xs font-semibold border border-line text-slate bg-white hover:border-line-deep">
            {t("Clear all")} ({activeFilters})
          </button>
        )}
        <span className="font-mono text-xs text-faint self-center ml-auto">{total} {t("jobs")}</span>
      </div>

      <div className="soft-card rounded-2xl p-3 space-y-2.5">
        <FilterRow label={t("Experience")}>
          {EXPERIENCE.map((o) => <Chip key={o.v || "all"} active={filters.exp === o.v} onClick={() => set({ exp: o.v })}>{t(o.label)}</Chip>)}
        </FilterRow>
        <FilterRow label={t("Posted")}>
          {POSTED.map((o) => <Chip key={o.v} active={filters.since_hours === o.v} onClick={() => set({ since_hours: o.v })}>{t(o.label)}</Chip>)}
        </FilterRow>
        <FilterRow label={t("Discovered")}>
          {DISCOVERED.map((o) => <Chip key={o.v || "all"} active={discovered === o.v}
            onClick={() => set(o.v === "today"
              ? { first_seen_today: 1, first_seen_hours: 0 }
              : { first_seen_today: 0, first_seen_hours: Number(o.v) || 0 })}>{t(o.label)}</Chip>)}
        </FilterRow>
        <FilterRow label={t("Location")}>
          <select aria-label={t("Location")} value={filters.city}
            onChange={(e) => set({ city: e.target.value })}
            className="bg-white border border-line rounded-full px-3 py-1.5 text-xs text-slate focus:outline-none focus:border-peri max-w-[240px]">
            <option value="">{t("All locations")}</option>
            {(locationsQ.data?.provinces || []).map((p) => (
              <option key={p.value} value={p.value}>{p.label}</option>
            ))}
            <option value="__unknown__">{t("Unknown province / city")}</option>
          </select>
        </FilterRow>
        <FilterRow label={t("Company size")}>
          <select aria-label={t("Company size")} value={filters.company_size}
            onChange={(e) => set({ company_size: e.target.value })}
            className="bg-white border border-line rounded-full px-3 py-1.5 text-xs text-slate focus:outline-none focus:border-peri">
            <option value="">{t("All sizes")}</option>
            {BUCKETS.map((b) => <option key={b} value={b}>{b}</option>)}
          </select>
        </FilterRow>
        <FilterRow label={t("Source")}>
          {SOURCES.map((s) => (
            <Chip key={s || "all"} active={filters.source === s} onClick={() => set({ source: s })}>{s || t("All")}</Chip>
          ))}
        </FilterRow>
        <FilterRow label={t("Status")}>
          {MARKS.map((o) => (
            <Chip key={o.v} active={filters.mark === o.v} onClick={() => setMark(o.v)}>{t(o.label)}</Chip>
          ))}
        </FilterRow>
        {filters.company_key && (
          <FilterRow label={t("Company")}>
            <button onClick={() => set({ company_key: "" })}
              className="px-2.5 py-1 rounded-full text-xs font-medium bg-peri-soft text-peri-deep border border-peri/30 hover:bg-peri/15">
              {filters.company_key.slice(0, 60)} ×
            </button>
          </FilterRow>
        )}

        {advanced && (
          <div className="grid gap-2.5 md:grid-cols-2 pt-2 border-t border-line">
            <FilterRow label={t("Level")}>
              <Chip active={!filters.level} onClick={() => set({ level: "" })}>{t("All")}</Chip>
              {(metaQ.data?.levels || []).filter((l) => l.n > 0).map((l) => (
                <Chip key={l.value} active={filters.level === l.value}
                  onClick={() => set({ level: filters.level === l.value ? "" : l.value })}>
                  {l.value} <span className="font-mono text-[10px] opacity-60">{l.n}</span>
                </Chip>
              ))}
            </FilterRow>
            <FilterRow label={t("Category")}>
              <select aria-label={t("Category")} value={filters.category}
                onChange={(e) => set({ category: e.target.value })}
                className="bg-white border border-line rounded-full px-3 py-1.5 text-xs text-slate focus:outline-none focus:border-peri max-w-[260px]">
                <option value="">{t("All")}</option>
                {(metaQ.data?.categories || []).slice(0, 30).map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
              </select>
            </FilterRow>
            <FilterRow label={t("Work mode")}>
              {WORK_MODES.map((o) => <Chip key={o.v || "all"} active={filters.work_mode === o.v} onClick={() => set({ work_mode: o.v })}>{t(o.label)}</Chip>)}
            </FilterRow>
            <FilterRow label={t("Salary")}>
              {[0, 20, 30, 40].map((v) => (
                <Chip key={v} active={filters.salary_min === v} onClick={() => set({ salary_min: v })}>
                  {v === 0 ? t("All") : `≥${v}tr`}
                </Chip>
              ))}
            </FilterRow>
          </div>
        )}
      </div>

      {jobsQ.isError ? (
        <p role="alert" className="text-coral p-6">Failed to load job table.</p>
      ) : (
        <div className="soft-card rounded-2xl overflow-hidden">
          <div className="overflow-auto max-h-[68vh] strip-scroll">
            <table className="w-full min-w-[1180px] border-collapse text-[12.5px]">
              <thead className="sticky top-0 z-10 bg-paper-deep/95 backdrop-blur">
                <tr className="text-left font-mono text-[10.5px] uppercase tracking-wider text-faint">
                  <Th>{t("Company size")}</Th>
                  <Th>{t("Company")}</Th>
                  <Th>{t("Job title")}</Th>
                  <Th>{t("Location")}</Th>
                  <Th>{t("Salary")}</Th>
                  <Th>{t("Level")}</Th>
                  <Th>{t("Category")}</Th>
                  <Th>{t("Skills")}</Th>
                  <Th>{t("Posted")}</Th>
                  <Th>{t("Source")}</Th>
                  <Th> </Th>
                </tr>
              </thead>
              <tbody>
                {rows.map((j) => {
                  const key = `${j.source}:${j.source_id}`;
                  return (
                    <RowGroup key={key} job={j} expanded={openKey === key}
                      onToggle={() => setOpenKey(openKey === key ? null : key)}
                      onApply={() => apply(j)}
                      onStar={() => void mark(j, { starred: j.starred ? 0 : 1 })}
                      onViewed={() => void mark(j, { viewed: j.viewed ? 0 : 1 })}
                      onHide={() => void mark(j, { hidden: j.hidden ? 0 : 1 })} t={t} />
                  );
                })}
                {!rows.length && (
                  <tr><td colSpan={11} className="px-4 py-16 text-center text-slate">
                    {jobsQ.isPending ? t("Loading…") : t("No jobs match these filters.")}
                  </td></tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between gap-2 px-4 py-2.5 border-t border-line bg-white">
            <span className="font-mono text-[11px] text-faint">
              {total ? `${(page - 1) * PAGE_SIZE + 1}–${Math.min(page * PAGE_SIZE, total)} / ${total}` : "0 / 0"}
            </span>
            <div className="flex items-center gap-2 font-mono text-sm">
              <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)}
                className="px-2.5 py-1 rounded-full border border-line bg-white disabled:opacity-30 hover:border-line-deep">←</button>
              <span className="text-faint text-[12px]">{page}/{pages}</span>
              <button disabled={page >= pages} onClick={() => setPage((p) => p + 1)}
                className="px-2.5 py-1 rounded-full border border-line bg-white disabled:opacity-30 hover:border-line-deep">→</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function RowGroup({ job: j, expanded, onToggle, onApply, onStar, onViewed, onHide, t }: {
  job: Job; expanded: boolean; onToggle: () => void; onApply: () => void;
  onStar: () => void; onViewed: () => void; onHide: () => void;
  t: (k: string) => string;
}) {
  return (
    <>
      <tr className={`border-t border-line hover:bg-paper/70 ${j.hidden ? "opacity-50" : ""} ${j.applied ? "bg-mint-soft/30" : ""}`}>
        <Td>
          {j.company_bucket ? (
            <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-paper border border-line font-semibold whitespace-nowrap" title={j.company_size_raw || j.company_bucket}>
              <span className="w-1.5 h-1.5 rounded-full" style={{ background: BUCKET_COLOR[j.company_bucket] || "#9aa0bf" }} />
              {j.company_bucket}
            </span>
          ) : <span className="text-faint">—</span>}
        </Td>
        <Td><span className="font-medium text-ink line-clamp-2">{j.company}</span></Td>
        <Td>
          <button onClick={onToggle} className="text-left font-semibold text-ink hover:text-peri-deep line-clamp-2">
            {j.title}
          </button>
          <div className="flex items-center gap-1 text-[10px] text-faint">
            {j.experience && <span>{j.experience}</span>}
            {!!j.starred && <span className="text-amber">★</span>}
            {!!j.applied && <span className="text-mint font-bold">APPLIED</span>}
            {!!j.viewed && !j.applied && <span>viewed</span>}
            {!!j.hidden && <span className="text-coral">hidden</span>}
          </div>
        </Td>
        <Td><span className="text-slate">{j.city || "—"}</span></Td>
        <Td><span className="font-mono text-[11.5px] text-amber">{j.salary && j.salary !== "N/A" ? j.salary : "—"}</span></Td>
        <Td><span className="text-slate">{j.level || "—"}</span></Td>
        <Td><span className="text-slate line-clamp-1">{j.category || "—"}</span></Td>
        <Td><span className="text-slate line-clamp-1">{(j.skills || []).slice(0, 5).join(", ") || "—"}</span></Td>
        <Td><span className="font-mono text-[11px] text-faint whitespace-nowrap">{j.posted_at?.slice(0, 10) || "—"}</span></Td>
        <Td><span className="font-mono text-[11px] text-faint">{j.source}</span></Td>
        <Td>
          <div className="flex items-center gap-1 justify-end">
            <button onClick={onToggle} aria-expanded={expanded}
              className={`px-2 py-1 rounded-md border text-[11px] font-semibold transition ${expanded ? "bg-navy text-white border-navy" : "bg-white border-line text-slate hover:border-peri hover:text-peri"}`}>
              {expanded ? "JD ▴" : "JD ▾"}
            </button>
            <button onClick={onStar} title={t("Star — keep to revisit (s)")}
              className={`px-2 py-1 rounded-md border text-[11px] ${j.starred ? "bg-amber-soft border-amber text-amber" : "bg-white border-line text-faint hover:border-line-deep"}`}>
              {j.starred ? "★" : "☆"}
            </button>
            <button onClick={onApply}
              className={`px-2 py-1 rounded-md text-[11px] font-bold border ${j.applied ? "bg-mint-soft text-mint border-mint/40" : "bg-peri text-white border-ink"}`}>
              {j.applied ? "✓ Applied" : "Apply →"}
            </button>
          </div>
        </Td>
      </tr>
      {expanded && (
        <tr className="border-t border-line bg-paper/50">
          <td colSpan={11} className="px-4 py-4">
            <JobDetailPanel job={j} onApply={onApply}
              onStar={onStar} onViewed={onViewed} onHide={onHide} t={t} />
          </td>
        </tr>
      )}
    </>
  );
}

function JobDetailPanel({ job, onApply, onStar, onViewed, onHide, t }: {
  job: Job; onApply: () => void;
  onStar: () => void; onViewed: () => void; onHide: () => void;
  t: (k: string) => string;
}) {
  const detail = useQuery({
    queryKey: ["job-detail", job.source, job.source_id],
    queryFn: () => fetchJobDetail(job),
    staleTime: 60_000,
  });
  const data = detail.data;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-bold text-ink">{job.title}</span>
        <span className="text-faint text-xs">{job.company}</span>
        <a href={job.url} target="_blank" rel="noreferrer" className="text-xs text-peri-deep font-semibold">source ↗</a>
        {job.company_url && <a href={job.company_url} target="_blank" rel="noreferrer" className="text-xs text-peri-deep">company profile ↗</a>}
        <span className="ml-auto flex gap-1.5">
          <button onClick={onViewed} className={`px-2 py-1 rounded-md border text-[11px] ${job.viewed ? "bg-navy text-white border-navy" : "bg-white border-line text-slate"}`}>👁 {t("Viewed")}</button>
          <button onClick={onStar} className={`px-2 py-1 rounded-md border text-[11px] ${job.starred ? "bg-amber-soft border-amber text-amber" : "bg-white border-line text-slate"}`}>★ {t("★ Starred")}</button>
          <button onClick={onHide} className={`px-2 py-1 rounded-md border text-[11px] ${job.hidden ? "bg-coral text-white border-coral" : "bg-white border-line text-slate"}`}>✕ {t("Not OK")}</button>
          <button onClick={onApply} className="px-2.5 py-1 rounded-md bg-peri text-white text-[11px] font-bold">{job.applied ? t("Applied") : t("Apply →")}</button>
        </span>
      </div>
      {detail.isPending ? <p className="text-faint text-sm">{t("Loading…")}</p>
        : detail.isError ? <p className="text-coral text-sm">{t("Failed to load details.")}</p>
        : <>
          <p className="text-xs text-faint">{data?.employment_type || t("Unknown contract type")} · {data?.date_source === "structured" ? t("Original posting date from source") : t("Estimated date from listing")}</p>
          <p className="whitespace-pre-wrap text-slate text-sm max-h-64 overflow-y-auto strip-scroll leading-relaxed">
            {data?.description || t("JD pending collection. Open the source page to view full details.")}
          </p>
          {data?.requirements && <div><h4 className="font-bold text-sm mb-1">{t("Requirements")}</h4><p className="whitespace-pre-wrap text-slate text-sm max-h-52 overflow-y-auto strip-scroll">{data.requirements}</p></div>}
          {data?.benefits && <div><h4 className="font-bold text-sm mb-1">{t("Benefits")}</h4><p className="whitespace-pre-wrap text-slate text-sm max-h-52 overflow-y-auto strip-scroll">{data.benefits}</p></div>}
        </>}
    </div>
  );
}

function FilterRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-1.5 flex-wrap">
      <span className="font-mono text-[10px] uppercase tracking-wider text-faint min-w-[74px]">{label}</span>
      <div className="flex flex-wrap gap-0.5">{children}</div>
    </div>
  );
}

function Chip({ active, children, onClick }: { active: boolean; children: React.ReactNode; onClick: () => void }) {
  return (
    <button onClick={onClick} aria-pressed={active}
      className={`px-2.5 py-1 rounded-full text-xs font-medium transition border
        ${active ? "bg-peri text-white border-peri shadow-sm" : "bg-white text-slate border-line hover:border-line-deep hover:text-ink"}`}>
      {children}
    </button>
  );
}

function Th({ children }: { children: React.ReactNode }) {
  return <th className="px-3 py-2.5 font-medium whitespace-nowrap">{children}</th>;
}

function Td({ children }: { children: React.ReactNode }) {
  return <td className="px-3 py-2 align-top">{children}</td>;
}
