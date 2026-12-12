import { useEffect, useMemo, useRef } from "react";
import { NavLink, useLocation, useNavigate, useNavigationType, useSearchParams } from "react-router-dom";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import type { Filters } from "./api";
import {
  parseFilters, serializeFilters, companyJobsFilters,
  fetchJobs, fetchStats, fetchTrend, fetchHealth,
} from "./api";
import { TrendChart, ExperienceChart, CategoryChart, SalaryChart } from "./Charts";
import Companies from "./Companies";
import JobExplorer from "./JobExplorer";
import ProvinceFilter from "./ProvinceFilter";
import SectionHead from "./SectionHead";
import Logo from "./Logo";
import { useAuth } from "./auth";
import { useT, useLang } from "./i18n";

// Route: "/" Jobs (job platform) · "/thong-ke" Stats · "/cong-ty" Companies.
// Bộ lọc sống trong URL → refresh/back-forward giữ nguyên, chia sẻ link được.

export default function App() {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const { state: authState, signOut } = useAuth();
  const authUser = authState.status === "ok" ? authState.username : null;
  const t = useT();
  const { lang, setLang } = useLang();

  const { filters } = useMemo(() => parseFilters(searchParams), [searchParams]);
  const view = location.pathname === "/thong-ke" ? "stats"
    : location.pathname === "/cong-ty" ? "companies" : "jobs";

  const setF = (f: Filters) => setSearchParams(serializeFilters(f, 1), { replace: true });
  // Nhảy sang Jobs kèm bộ lọc mới (từ Công ty / biểu đồ) — push để Back quay lại.
  const goJobsWith = (f: Filters) => {
    const qs = serializeFilters(f, 1);
    navigate(qs ? { pathname: "/", search: `?${qs}` } : "/");
  };
  const goHome = () => navigate("/");

  // Scroll restoration: mỗi history entry nhớ vị trí cuộn; đổi view thì lên đầu.
  const navType = useNavigationType();
  const yRef = useRef(0);
  const lastEntryKey = useRef("");
  const prevPath = useRef("");
  useEffect(() => {
    const onScroll = () => { yRef.current = window.scrollY; };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);
  useEffect(() => {
    if (lastEntryKey.current) {
      sessionStorage.setItem("sv:" + lastEntryKey.current, String(yRef.current));
    }
    if (navType === "POP") {
      const y = Number(sessionStorage.getItem("sv:" + location.key) || 0);
      requestAnimationFrame(() => window.scrollTo(0, y));
    } else if (location.pathname !== prevPath.current) {
      window.scrollTo(0, 0);
    }
    prevPath.current = location.pathname;
    lastEntryKey.current = location.key;
  }, [location.key, navType]);

  const health = useQuery({ queryKey: ["health"], queryFn: fetchHealth, refetchInterval: 60_000 });
  const stats = useQuery({
    queryKey: ["stats", filters],
    queryFn: () => fetchStats(filters),
    refetchInterval: 60_000,
    placeholderData: keepPreviousData,
  });
  const trend = useQuery({
    queryKey: ["trend", filters],
    queryFn: () => fetchTrend(filters),
    refetchInterval: 300_000,
    placeholderData: keepPreviousData,
    enabled: view === "stats",
  });
  const salaryQ = useQuery({
    queryKey: ["salary-jobs", filters],
    queryFn: () => fetchJobs(filters, 1),
    placeholderData: keepPreviousData,
    enabled: view === "stats",
  });

  const today = new Date();
  const dateLine = `${t("T")}${today.getDay() === 0 ? t("CN") : today.getDay() + 1} · ${String(today.getDate()).padStart(2, "0")}/${String(today.getMonth() + 1).padStart(2, "0")}`;

  return (
    <div className="min-h-screen paper-bg text-ink">
      <header className="fixed top-3 inset-x-0 z-30 px-3">
        <div className="mx-auto max-w-[1120px] rounded-2xl bg-white/90 backdrop-blur border border-line shadow-[0_2px_6px_rgba(24,28,64,0.05),0_16px_40px_-20px_rgba(24,28,64,0.25)]">
          <div className="flex items-center justify-between gap-2 px-3 py-2">
            <button onClick={goHome} className="flex items-center gap-2.5 hover:opacity-80 transition shrink-0" aria-label={t("Home")}>
              <Logo size={34} />
              <span className="font-extrabold tracking-tight text-[16px] hidden sm:block">Job Hunt</span>
              <span className="hidden lg:inline font-mono text-[11px] text-faint">{dateLine}</span>
            </button>
            <nav className="flex rounded-full bg-paper p-1" aria-label={t("View mode")}>
              {([["/", t("Jobs"), "end"], ["/thong-ke", t("Stats"), ""], ["/cong-ty", t("Companies"), ""]] as const).map(([to, label, end]) => (
                <NavLink key={to} to={to} end={end === "end"}
                  className={({ isActive }) => `px-3.5 md:px-4 py-1.5 rounded-full text-[13px] font-semibold transition
                    ${isActive ? "bg-navy text-white shadow-sm" : "text-slate hover:text-ink"}`}>{label}</NavLink>
              ))}
            </nav>
            <div className="hidden md:flex items-center gap-1.5 font-mono text-[11px] text-faint">
              <span className="px-2 py-1 rounded-full bg-paper border border-line">+{stats.data?.new_24h ?? "–"}/24h</span>
              <span className="px-2 py-1 rounded-full bg-paper border border-line">{stats.data?.total ?? "–"} {t("jobs")}</span>
            </div>
            <button onClick={() => setLang(lang === "en" ? "vi" : "en")}
              className="px-2.5 py-1.5 rounded-full text-[11px] font-mono font-semibold border border-line bg-white text-slate hover:border-line-deep"
              aria-label={t("Language")}>
              {lang === "en" ? "VI" : "EN"}
            </button>
            {authUser && (
              <button onClick={signOut} title={`${t("Sign out")} (${authUser})`} aria-label={t("Sign out")}
                className="w-7 h-7 shrink-0 rounded-full bg-navy text-white text-[11px] font-extrabold flex items-center justify-center hover:bg-peri transition">
                {authUser[0].toUpperCase()}
              </button>
            )}
          </div>
        </div>
      </header>

      <div className="max-w-[1120px] mx-auto px-4 md:px-6 pt-[76px]">
        <div className="flex items-center gap-3 flex-wrap py-2.5 text-[13px]">
          <ProvinceFilter value={filters.city} onChange={(city) => setF({ ...filters, city })} />
          <span className="ml-auto flex gap-2 flex-wrap font-mono text-[11px]">
            {health.data?.sources.map((s) => <span key={s.source} title={`${s.finished_at || t("Not run yet")} · ${s.note || s.status}`}
              className={s.healthy ? "text-mint" : "text-coral"}>● {s.source}{s.status === "partial" ? ` (${t("partial")})` : ""}</span>)}
            {health.isError && <span className="text-coral">Failed to load crawler status</span>}
          </span>
        </div>
      </div>

      {view === "companies" ? (
        <main className="max-w-[1120px] mx-auto px-4 md:px-6 pb-10">
          <Companies city={filters.city} onFilterCompany={(c) => goJobsWith(companyJobsFilters(c, filters.city))} />
        </main>
      ) : view === "stats" ? (
        <main className="max-w-[1120px] mx-auto px-4 md:px-6 pb-10 space-y-5">
          <SectionHead eyebrow={t("MARKET")} title={<>{t("Overview by")} <em className="accent-italic">{t("current filters")}</em>.</>} />
          <div className="grid gap-4 md:grid-cols-2">
            <TrendChart trend={trend.data} />
            <ExperienceChart stats={stats.data} onPick={(v) => goJobsWith({ ...filters, exp: v === "4" || v === "5+" ? "5" : v })} />
            <CategoryChart stats={stats.data} />
            <SalaryChart jobs={salaryQ.data?.jobs ?? []} />
          </div>
        </main>
      ) : (
        <main className="max-w-[1280px] mx-auto px-4 md:px-6 pb-10">
          <JobExplorer filters={filters} setF={setF} />
        </main>
      )}
    </div>
  );
}
