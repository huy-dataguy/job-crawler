import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient, keepPreviousData } from "@tanstack/react-query";
import type { Filters, Job, MarkState, Meta } from "./api";
import {
  DEFAULT_FILTERS, apiGet, fetchLocations, fetchJobDetail, markJob, filterParams,
} from "./api";
import { BUCKETS, BUCKET_COLOR } from "./company";
import SectionHead from "./SectionHead";
import { useT } from "./i18n";

const PAGE_SIZE = 40;
const SOURCES = ["", "itviec", "topcv", "topdev"];
const ROLE_OPTIONS = [
  { v: "de", label: "Data Engineer" },
  { v: "backend", label: "Backend" },
  { v: "fullstack", label: "Fullstack" },
  { v: "ds", label: "Data Science" },
];
const ROLE_LABEL: Record<string, string> = Object.fromEntries(
  ROLE_OPTIONS.map((r) => [r.v, r.label]),
);
const PROFILE_SKILLS = ["Python", "SQL", "Spark", "Kafka", "Airflow", "dbt", "React", "FastAPI"];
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
const NEW_OPTIONS = [
  { v: "today", label: "Today" },
  { v: 24, label: "24h" },
  { v: 72, label: "3 days" },
  { v: 168, label: "7 days" },
] as const;
const SORTS = [
  { v: "relevance", label: "Best match" },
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
const MATCH_LEVELS = [0, 40, 60, 80];

type JobPage = { total: number; jobs: Job[] };

export default function JobExplorer({ filters, setF }: {
  filters: Filters;
  setF: (f: Filters) => void;
}) {
  const t = useT();
  const qc = useQueryClient();
  const [query, setQuery] = useState(filters.q);
  const [showFilters, setShowFilters] = useState(false);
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
    const p = new URLSearchParams(filterParams(filters));
    p.set("limit", String(PAGE_SIZE));
    p.set("offset", String((page - 1) * PAGE_SIZE));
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
  const selectedRoles = filters.role ? filters.role.split(",").filter(Boolean) : [];
  const newValue = filters.first_seen_today ? "today" : filters.first_seen_hours || 0;
  const activeFilters = [
    filters.q, filters.city, filters.company_key, filters.company_size,
    filters.source, filters.exp, filters.level, filters.category,
    filters.work_mode, filters.mark !== "all" ? "1" : "",
    filters.salary_min ? "1" : "", filters.since_hours ? "1" : "",
    filters.role ? "1" : "", newValue ? "1" : "",
    filters.relevance_min !== DEFAULT_FILTERS.relevance_min ? "1" : "",
  ].filter(Boolean).length;

  const set = (patch: Partial<Filters>) => setF({ ...filters, ...patch });
  const setMark = (mark: MarkState) => set({
    mark, show_hidden: mark === "hidden" ? 1 : 0,
  });
  const reset = () => setF({ ...DEFAULT_FILTERS });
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
  const toggleRole = (v: string) => {
    const next = selectedRoles.includes(v)
      ? selectedRoles.filter((r) => r !== v)
      : [...selectedRoles, v];
    set({ role: next.join(",") });
  };
  const toggleNew = (v: "today" | number) => {
    if (v === "today") set({ first_seen_today: 1, first_seen_hours: 0 });
    else set({ first_seen_today: 0, first_seen_hours: Number(v) || 0 });
  };
  const openJob = (j: Job, key: string) => {
    setOpenKey(openKey === key ? null : key);
    if (openKey !== key && !j.viewed) void mark(j, { viewed: 1 });
  };

  return (
    <div className="space-y-4">
      <SectionHead eyebrow={t("FOR YOU")} title={<>Jobs that <em className="accent-italic">fit you</em>.</>} />
      <p className="text-slate text-[15px] max-w-2xl -mt-1">
        {t("Ranked by how well each job matches your CV — Data Engineer first, Fullstack/Backend second. Narrow it down with a few taps.")}
      </p>

      <div className="grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)]">
        <aside className="space-y-4 lg:sticky lg:top-[88px] lg:self-start">
          <ProfileCard filters={filters} set={set} onReset={reset} t={t} />
          {showFilters && (
            <FilterPanel filters={filters} set={set} setMark={setMark} reset={reset}
              selectedRoles={selectedRoles} toggleRole={toggleRole}
              newValue={newValue} toggleNew={toggleNew}
              meta={metaQ.data} locations={locationsQ.data?.provinces || []} t={t} />
          )}
        </aside>

        <section className="space-y-3 min-w-0">
          <div className="soft-card rounded-2xl p-3 space-y-2 lg:sticky lg:top-[88px] z-20">
            <div className="flex gap-2 flex-wrap items-center">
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
              <button onClick={() => setShowFilters(!showFilters)} aria-pressed={showFilters}
                className={`px-3.5 py-2 rounded-full text-xs font-semibold border transition ${showFilters ? "bg-peri-soft text-peri-deep border-peri/40" : "bg-white text-slate border-line hover:border-line-deep"}`}>
                {t("Filters")}{activeFilters ? ` (${activeFilters})` : ""}
              </button>
              {activeFilters > 0 && (
                <button onClick={reset} className="px-3 py-2 rounded-full text-xs font-semibold border border-line text-slate bg-white hover:border-line-deep">
                  {t("Clear filters")}
                </button>
              )}
              <span className="font-mono text-xs text-faint self-center ml-auto">{total} {t("jobs")}</span>
            </div>
            <div className="flex gap-1.5 flex-wrap items-center">
              <span className="font-mono text-[10px] tracking-wider text-faint mr-1">{t("MATCH")}</span>
              {MATCH_LEVELS.map((v) => (
                <Chip key={v} active={filters.relevance_min === v} onClick={() => set({ relevance_min: v })}>
                  {v === 0 ? t("All") : `≥${v}`}
                </Chip>
              ))}
              <span className="w-px h-4 bg-line mx-1.5" />
              <span className="font-mono text-[10px] tracking-wider text-faint mr-1">{t("NEW")}</span>
              {NEW_OPTIONS.map((o) => (
                <Chip key={o.v} active={newValue === o.v} onClick={() => toggleNew(o.v)}>{t(o.label)}</Chip>
              ))}
              <Chip active={filters.work_mode === "remote"}
                onClick={() => set({ work_mode: filters.work_mode === "remote" ? "" : "remote" })}>
                {t("Remote")}
              </Chip>
              {selectedRoles.map((r) => (
                <Chip key={r} active onClick={() => toggleRole(r)}>{ROLE_LABEL[r] || r} ×</Chip>
              ))}
            </div>
          </div>

          {jobsQ.isError ? (
            <p role="alert" className="text-coral p-6">{t("Failed to load jobs.")}</p>
          ) : !rows.length ? (
            <div className="soft-card rounded-2xl p-10 text-center space-y-3">
              <p className="text-[17px] font-extrabold">{t("No jobs fit your filters")}</p>
              <p className="text-slate text-sm">{t("Lower the match threshold or clear a filter.")}</p>
              <button onClick={reset} className="rounded-full bg-navy text-white px-5 py-2 text-sm font-bold press-hard">
                {t("Reset to my profile")}
              </button>
            </div>
          ) : (
            <div className="space-y-2.5">
              {rows.map((j) => {
                const key = `${j.source}:${j.source_id}`;
                return (
                  <JobCard key={key} job={j} expanded={openKey === key}
                    onToggle={() => openJob(j, key)}
                    onApply={() => apply(j)}
                    onStar={() => void mark(j, { starred: j.starred ? 0 : 1 })}
                    onHide={() => void mark(j, { hidden: j.hidden ? 0 : 1 })} t={t} />
                );
              })}
            </div>
          )}

          {total > 0 && (
            <div className="flex items-center justify-between gap-2 px-1 py-1">
              <span className="font-mono text-[11px] text-faint">
                {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, total)} / {total}
              </span>
              <div className="flex items-center gap-2 font-mono text-sm">
                <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)}
                  className="px-2.5 py-1 rounded-full border border-line bg-white disabled:opacity-30 hover:border-line-deep">←</button>
                <span className="text-faint text-[12px]">{page}/{pages}</span>
                <button disabled={page >= pages} onClick={() => setPage((p) => p + 1)}
                  className="px-2.5 py-1 rounded-full border border-line bg-white disabled:opacity-30 hover:border-line-deep">→</button>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function ProfileCard({ filters, set, onReset, t }: {
  filters: Filters; set: (p: Partial<Filters>) => void;
  onReset: () => void; t: (k: string) => string;
}) {
  const deOnly = filters.role === "de";
  return (
    <div className="soft-card rounded-2xl p-4 space-y-3">
      <div className="flex items-center justify-between">
        <span className="font-mono text-[10px] tracking-[0.18em] text-faint">{t("YOUR PROFILE")}</span>
        <button onClick={onReset} className="text-[11px] font-semibold text-peri-deep hover:underline">{t("Reset")}</button>
      </div>
      <div>
        <p className="text-[17px] font-extrabold tracking-tight">Data Engineer</p>
        <p className="text-[12px] text-slate">Fullstack / Backend · Fresher–Middle</p>
      </div>
      <div className="flex flex-wrap gap-1">
        {PROFILE_SKILLS.map((s) => (
          <span key={s} className="px-2 py-0.5 rounded-full bg-paper border border-line text-[10.5px] text-slate">{s}</span>
        ))}
      </div>
      <p className="text-[11.5px] text-faint leading-relaxed">
        {t("Match score 0–100 is computed from your CV. Data Engineer is the main direction; Fullstack/Backend is secondary.")}
      </p>
      <div className="flex flex-wrap gap-1.5">
        <Chip active={deOnly} onClick={() => set({ role: deOnly ? "" : "de" })}>{t("Data Engineer only")}</Chip>
        <Chip active={filters.relevance_min >= 60}
          onClick={() => set({ relevance_min: filters.relevance_min >= 60 ? 40 : 60 })}>{t("Strong match 60+")}</Chip>
        <Chip active={filters.work_mode === "remote"}
          onClick={() => set({ work_mode: filters.work_mode === "remote" ? "" : "remote" })}>{t("Remote")}</Chip>
        <Chip active={filters.city === "Hồ Chí Minh"}
          onClick={() => set({ city: filters.city === "Hồ Chí Minh" ? "" : "Hồ Chí Minh" })}>{t("TP.HCM")}</Chip>
        <Chip active={filters.exp === "2"}
          onClick={() => set({ exp: filters.exp === "2" ? "" : "2" })}>{t("≤2 years")}</Chip>
      </div>
    </div>
  );
}

function FilterPanel({ filters, set, setMark, reset, selectedRoles, toggleRole, newValue, toggleNew, meta, locations, t }: {
  filters: Filters; set: (p: Partial<Filters>) => void;
  setMark: (m: MarkState) => void; reset: () => void;
  selectedRoles: string[]; toggleRole: (v: string) => void;
  newValue: "today" | number; toggleNew: (v: "today" | number) => void;
  meta?: Meta; locations: { value: string; label: string }[];
  t: (k: string) => string;
}) {
  return (
    <div className="soft-card rounded-2xl p-3 space-y-2.5">
      <div className="flex items-center justify-between">
        <span className="font-mono text-[10px] tracking-[0.18em] text-faint">{t("FILTERS")}</span>
        <button onClick={reset} className="text-[11px] font-semibold text-peri-deep hover:underline">{t("Reset")}</button>
      </div>
      <FilterRow label={t("Roles")}>
        <Chip active={!selectedRoles.length} onClick={() => set({ role: "" })}>{t("All")}</Chip>
        {ROLE_OPTIONS.map((r) => (
          <Chip key={r.v} active={selectedRoles.includes(r.v)} onClick={() => toggleRole(r.v)}>{t(r.label)}</Chip>
        ))}
      </FilterRow>
      <FilterRow label={t("Experience")}>
        {EXPERIENCE.map((o) => <Chip key={o.v || "all"} active={filters.exp === o.v} onClick={() => set({ exp: o.v })}>{t(o.label)}</Chip>)}
      </FilterRow>
      <FilterRow label={t("Level")}>
        <Chip active={!filters.level} onClick={() => set({ level: "" })}>{t("All")}</Chip>
        {(meta?.levels || []).filter((l) => l.n > 0).map((l) => (
          <Chip key={l.value} active={filters.level === l.value}
            onClick={() => set({ level: filters.level === l.value ? "" : l.value })}>
            {l.value} <span className="font-mono text-[10px] opacity-60">{l.n}</span>
          </Chip>
        ))}
      </FilterRow>
      <FilterRow label={t("Salary")}>
        {[0, 15, 20, 30, 40].map((v) => (
          <Chip key={v} active={filters.salary_min === v} onClick={() => set({ salary_min: v })}>
            {v === 0 ? t("All") : `≥${v}tr`}
          </Chip>
        ))}
      </FilterRow>
      <FilterRow label={t("Location")}>
        <select aria-label={t("Location")} value={filters.city}
          onChange={(e) => set({ city: e.target.value })}
          className="bg-white border border-line rounded-full px-3 py-1.5 text-xs text-slate focus:outline-none focus:border-peri max-w-[240px]">
          <option value="">{t("All locations")}</option>
          {locations.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
          <option value="__unknown__">{t("Unknown province / city")}</option>
        </select>
      </FilterRow>
      <FilterRow label={t("Work mode")}>
        {WORK_MODES.map((o) => <Chip key={o.v || "all"} active={filters.work_mode === o.v} onClick={() => set({ work_mode: o.v })}>{t(o.label)}</Chip>)}
      </FilterRow>
      <FilterRow label={t("New")}>
        {NEW_OPTIONS.map((o) => <Chip key={o.v} active={newValue === o.v} onClick={() => toggleNew(o.v)}>{t(o.label)}</Chip>)}
      </FilterRow>
      <FilterRow label={t("Posted")}>
        {POSTED.map((o) => <Chip key={o.v} active={filters.since_hours === o.v} onClick={() => set({ since_hours: o.v })}>{t(o.label)}</Chip>)}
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
        {MARKS.map((o) => <Chip key={o.v} active={filters.mark === o.v} onClick={() => setMark(o.v)}>{t(o.label)}</Chip>)}
      </FilterRow>
      <FilterRow label={t("Category")}>
        <select aria-label={t("Category")} value={filters.category}
          onChange={(e) => set({ category: e.target.value })}
          className="bg-white border border-line rounded-full px-3 py-1.5 text-xs text-slate focus:outline-none focus:border-peri max-w-[260px]">
          <option value="">{t("All")}</option>
          {(meta?.categories || []).slice(0, 30).map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
        </select>
      </FilterRow>
      {filters.company_key && (
        <FilterRow label={t("Company")}>
          <button onClick={() => set({ company_key: "" })}
            className="px-2.5 py-1 rounded-full text-xs font-medium bg-peri-soft text-peri-deep border border-peri/30 hover:bg-peri/15">
            {filters.company_key.slice(0, 60)} ×
          </button>
        </FilterRow>
      )}
    </div>
  );
}

function JobCard({ job: j, expanded, onToggle, onApply, onStar, onHide, t }: {
  job: Job; expanded: boolean; onToggle: () => void; onApply: () => void;
  onStar: () => void; onHide: () => void; t: (k: string) => string;
}) {
  const score = j.relevance ?? 0;
  const tone = score >= 80 ? "border-mint/50 bg-mint-soft text-mint"
    : score >= 60 ? "border-peri/50 bg-peri-soft text-peri-deep"
    : score >= 40 ? "border-amber/50 bg-amber-soft text-amber"
    : "border-line bg-paper text-faint";
  const roles = j.roles || [];
  const roleLabels = new Set(roles.map((r) => ROLE_LABEL[r]).filter(Boolean));
  const matched = (j.matched || []).filter((m) => !roleLabels.has(m));
  return (
    <article className={`soft-card rounded-2xl p-4 transition hover:border-line-deep ${j.hidden ? "opacity-50" : ""} ${j.applied ? "ring-1 ring-mint/30" : ""}`}>
      <div className="flex items-start gap-3">
        <div className={`w-14 h-14 shrink-0 rounded-2xl border flex flex-col items-center justify-center ${tone}`}
          title={`${t("Match score")}: ${score}/100`}>
          <span className="text-[18px] font-extrabold leading-none">{j.relevance ?? "—"}</span>
          <span className="font-mono text-[8px] tracking-wider mt-0.5">MATCH</span>
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <button onClick={onToggle}
                className="text-left font-extrabold text-[15px] leading-snug hover:text-peri-deep line-clamp-2">
                {j.title}
              </button>
              <p className="mt-0.5 text-[12.5px] text-slate line-clamp-1">
                {j.company}{j.city ? ` · ${j.city}` : ""}
                {j.company_bucket && (
                  <span className="inline-flex items-center gap-1 ml-1.5" title={j.company_size_raw || j.company_bucket}>
                    <span className="w-1.5 h-1.5 rounded-full" style={{ background: BUCKET_COLOR[j.company_bucket] || "#9aa0bf" }} />
                    {j.company_bucket}
                  </span>
                )}
              </p>
            </div>
            <div className="flex items-center gap-1 shrink-0">
              <button onClick={onStar} title={t("Star — keep to revisit")}
                className={`w-7 h-7 rounded-full border text-[13px] ${j.starred ? "bg-amber-soft border-amber text-amber" : "bg-white border-line text-faint hover:border-line-deep"}`}>
                {j.starred ? "★" : "☆"}
              </button>
              <button onClick={onHide} title={t("Not OK — hide")}
                className={`w-7 h-7 rounded-full border text-[12px] ${j.hidden ? "bg-coral text-white border-coral" : "bg-white border-line text-faint hover:border-coral hover:text-coral"}`}>
                ✕
              </button>
            </div>
          </div>
          <div className="mt-2 flex flex-wrap gap-1">
            {roles.map((r) => (
              <span key={r} className="px-2 py-0.5 rounded-full bg-navy/5 border border-navy/10 text-[10px] font-bold text-navy">
                {ROLE_LABEL[r] || r}
              </span>
            ))}
            {matched.slice(0, 6).map((m) => (
              <span key={m} className="px-2 py-0.5 rounded-full bg-paper border border-line text-[10.5px] text-slate">{m}</span>
            ))}
            {!roles.length && !matched.length && (
              <span className="text-[11px] text-faint">{t("No matched skills yet")}</span>
            )}
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-slate">
            <span className="text-amber font-mono">{j.salary && j.salary !== "N/A" ? j.salary : t("Negotiable")}</span>
            <span>{j.level || j.experience || "—"}</span>
            <span>{j.posted_text || j.posted_at?.slice(0, 10) || "—"}</span>
            {j.work_mode && <span>{t(j.work_mode)}</span>}
            <span className="ml-auto font-mono text-[10px] text-faint">{j.source}</span>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button onClick={onToggle}
              className={`px-2.5 py-1 rounded-full border text-[11px] font-semibold ${expanded ? "bg-navy text-white border-navy" : "bg-white border-line text-slate hover:border-peri hover:text-peri"}`}>
              {expanded ? t("Hide JD") : t("View JD")}
            </button>
            <button onClick={onApply}
              className={`px-3 py-1 rounded-full text-[11.5px] font-bold border ${j.applied ? "bg-mint-soft text-mint border-mint/40" : "bg-navy text-white border-navy"}`}>
              {j.applied ? t("Applied") : t("Apply →")}
            </button>
            <a href={j.url} target="_blank" rel="noreferrer" className="text-[11.5px] text-peri-deep font-semibold">{t("Source")} ↗</a>
            {j.company_url && <a href={j.company_url} target="_blank" rel="noreferrer" className="text-[11.5px] text-peri-deep">{t("Company")} ↗</a>}
          </div>
        </div>
      </div>
      {expanded && (
        <div className="mt-3 border-t border-line pt-3">
          <JobDetailPanel job={j} t={t} />
        </div>
      )}
    </article>
  );
}

function JobDetailPanel({ job, t }: { job: Job; t: (k: string) => string }) {
  const detail = useQuery({
    queryKey: ["job-detail", job.source, job.source_id],
    queryFn: () => fetchJobDetail(job),
    staleTime: 60_000,
  });
  const data = detail.data;
  if (detail.isPending) return <p className="text-faint text-sm">{t("Loading…")}</p>;
  if (detail.isError) return <p className="text-coral text-sm">{t("Failed to load details.")}</p>;
  return (
    <div className="space-y-3">
      <p className="text-xs text-faint">
        {data?.employment_type || t("Unknown contract type")} · {data?.date_source === "structured"
          ? t("Original posting date from source") : t("Estimated date from listing")}
      </p>
      <p className="whitespace-pre-wrap text-slate text-sm max-h-64 overflow-y-auto strip-scroll leading-relaxed">
        {data?.description || t("JD pending collection. Open the source page to view full details.")}
      </p>
      {data?.requirements && (
        <div>
          <h4 className="font-bold text-sm mb-1">{t("Requirements")}</h4>
          <p className="whitespace-pre-wrap text-slate text-sm max-h-52 overflow-y-auto strip-scroll">{data.requirements}</p>
        </div>
      )}
      {data?.benefits && (
        <div>
          <h4 className="font-bold text-sm mb-1">{t("Benefits")}</h4>
          <p className="whitespace-pre-wrap text-slate text-sm max-h-52 overflow-y-auto strip-scroll">{data.benefits}</p>
        </div>
      )}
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
