import { authToken, signOut } from "./auth";

export type Meta = {
  sources: string[];
  categories: { name: string; n: number }[];
  experience: { value: string; name: string; n: number }[];
  top_tags: { name: string; n: number }[];
  top_skills: { name: string; n: number }[];
  levels: { value: string; n: number }[];
  role_counts: Record<string, number>;
  company_sizes: { bucket: string; n: number }[];
  it_count: number;
  non_it_count: number;
};

// Vị trí một công ty đang tuyển (gom từ jobs còn mở theo category + role)
export type HiringRole = { name: string; n: number };

export type Job = {
  effective_status: "open" | "closed" | "unknown";
  status: string;
  status_reason: string | null;
  detail_checked_at: string | null;
  valid_through: string | null;
  date_source: string;
  work_mode: string | null;
  employment_type: string | null;
  company_url: string | null;
  source: string;
  source_id: string;
  title: string;
  company: string;
  url: string;
  city: string;
  salary: string;
  experience: string;
  exp_min: number | null;
  category: string;
  tags: string[];
  skills: string[];
  is_it: number;
  level: string;
  salary_min: number | null;
  salary_max: number | null;
  posted_text: string;
  posted_at: string | null;
  relevance: number | null;
  matched: string[];
  roles: string[];
  first_seen_at: string;
  last_seen_at: string;
  is_new: number;
  viewed: number;
  hidden: number;
  applied: number;
  starred: number;
  company_size_raw: string | null;
  company_bucket: string | null;
  company_num_employees: string | null;
  company_key: string | null;
};

export type Stats = {
  total: number;
  active: number;
  new_24h: number;
  companies: number;
  top_exp: { experience: string; n: number }[];
  top_categories: { category: string; n: number }[];
  topcv_top_exp: { experience: string; n: number }[];
  itviec_top_categories: { category: string; n: number }[];
  queue?: { unseen: number; viewed: number; applied: number; hidden: number; starred: number };
  generated_at: string;
};

export type MarkState = "unseen" | "viewed" | "applied" | "hidden" | "starred" | "all";

export type Filters = {
  status: "open" | "closed" | "unknown" | "all";
  city: string;
  work_mode: string;
  q: string;
  source: string;
  category: string;
  exp: string;
  tag: string;
  skill: string;
  level: string;
  salary_min: number;
  it_only: number;
  since_hours: number;
  sort: string;
  show_hidden: number;
  company_size: string;
  mark: MarkState;
  company_key: string; // khóa công ty chuẩn — cùng khóa với company card
  role: string; // "de,backend,fullstack,ds" — hướng ứng tuyển, rỗng = mọi ngành
  relevance_min: number; // chỉ hiện job có điểm match >= mức này
  first_seen_hours: number; // crawler phát hiện trong N giờ qua (0 = tất cả)
  first_seen_today: number; // crawler phát hiện trong ngày hôm nay (giờ VN)
};

// Jobs mặc định = job IT còn mở, chấm theo CV của Huy. `relevance_min=40`
// cắt phần lớn job ngoài hướng DE/Fullstack nhưng vẫn đủ rộng để không bỏ lỡ
// job tốt; sort mặc định là "relevance" thay vì "posted".
export const DEFAULT_FILTERS: Filters = {
  q: "", source: "", category: "", exp: "", tag: "", skill: "", level: "",
  salary_min: 0, it_only: 1, since_hours: 0, sort: "relevance", show_hidden: 0,
  company_size: "", mark: "all", company_key: "",
  status: "open", city: "", work_mode: "",
  role: "", relevance_min: 40, first_seen_hours: 0, first_seen_today: 0,
};

const NUM_KEYS = new Set(["salary_min", "it_only", "since_hours", "show_hidden",
  "relevance_min", "first_seen_hours", "first_seen_today"]);

export function parseFilters(sp: URLSearchParams): { filters: Filters; page: number } {
  const f = { ...DEFAULT_FILTERS };
  sp.forEach((v, k) => {
    if (k !== "page" && k in f) {
      (f as Record<string, unknown>)[k] = NUM_KEYS.has(k) ? Number(v) : v;
    }
  });
  return { filters: f, page: Math.max(1, Number(sp.get("page")) || 1) };
}

export function serializeFilters(f: Filters, page: number): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(f)) {
    if (v !== DEFAULT_FILTERS[k as keyof Filters]) sp.set(k, String(v));
  }
  if (page > 1) sp.set("page", String(page));
  return sp.toString();
}

/** Bộ lọc khi nhảy từ Công ty → Jobs: dùng đúng company_key của card,
 *  nên danh sách job luôn khớp với job_count hiển thị. */
export function companyJobsFilters(c: { company_key: string }, city: string): Filters {
  return {
    ...DEFAULT_FILTERS,
    city,
    company_key: c.company_key,
    mark: "all",
  };
}

/** fetch kèm Bearer token của phiên đăng nhập. 401 → signOut ngay để
 *  AuthGate quay về màn đăng nhập thay vì để các query chết treo. */
export async function apiFetch(url: string, init?: RequestInit): Promise<Response> {
  const token = await authToken();
  const headers = new Headers(init?.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const r = await fetch(url, { ...init, headers });
  if (r.status === 401) {
    signOut();
    throw new Error(`401 ${url}`);
  }
  return r;
}

export async function apiGet<T>(url: string): Promise<T> {
  const r = await apiFetch(url);
  if (!r.ok) throw new Error(`${r.status} ${url}`);
  return r.json();
}

async function get<T>(url: string): Promise<T> {
  return apiGet<T>(url);
}

export function filterParams(f: Filters): string {
  const p = new URLSearchParams();
  p.set("it_only", String(f.it_only ?? 1));
  p.set("since_hours", String(f.since_hours || "0"));
  p.set("salary_min", String(f.salary_min || "0"));
  p.set("relevance_min", String(f.relevance_min || "0"));
  p.set("show_hidden", String(f.show_hidden ?? 0));
  if (f.company_size) p.set("company_size", f.company_size);
  p.set("sort", f.sort || "relevance");
  if (f.mark && f.mark !== "all") p.set("mark", f.mark);
  if (f.company_key) p.set("company_key", f.company_key);
  for (const [k, v] of Object.entries(f)) {
    if (["it_only", "since_hours", "salary_min", "relevance_min", "sort",
         "show_hidden", "company_size", "mark", "company_key"].includes(k)) continue;
    if (v) p.set(k, String(v));
  }
  return p.toString();
}

export const fetchMeta = (f: Filters) => get<Meta>("/api/meta?" + filterParams(f));

export const fetchStats = (f: Filters) =>
  get<Stats>("/api/stats?" + filterParams(f));

export const fetchTrend = (f: Filters) =>
  get<{ sources: string[]; days: any[] }>("/api/trend?days=14&" + filterParams(f));

export function fetchJobs(f: Filters, page: number) {
  const p = new URLSearchParams(filterParams(f));
  p.set("offset", String((page - 1) * 50));
  p.set("limit", "50");
  return get<{ total: number; jobs: Job[] }>("/api/jobs?" + p.toString());
}

export async function markJob(source: string, source_id: string, patch: { viewed?: number; hidden?: number; applied?: number; starred?: number }) {
  const r = await apiFetch("/api/mark", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source, source_id, ...patch }),
  });
  if (!r.ok) throw new Error(`${r.status} /api/mark`);
  return r.json();
}

/** Export CSV cần Authorization header — thẻ <a href> trực tiếp không gắn
 *  được nên tải bằng fetch rồi bung blob xuống file. */
export async function downloadCompaniesCsv(query: string | URLSearchParams) {
  const r = await apiFetch(`/api/companies/export?${query}`);
  if (!r.ok) throw new Error(`${r.status} /api/companies/export`);
  const blob = await r.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "companies.csv";
  a.click();
  URL.revokeObjectURL(a.href);
}

export type Health = {
  status: string;
  generated_at: string;
  counts: {total_jobs: number; recent_open: number; company_profiles: number};
  sources: {source: string; status: string; healthy: boolean; finished_at?: string; note?: string}[];
};
export const fetchHealth = () => get<Health>("/api/health");
export const fetchLocations = () => get<{provinces: {value: string; label: string}[]}>("/api/locations");
export type JobDetail = Job & {description: string | null; requirements: string | null; benefits: string | null; application_url: string | null};
export const fetchJobDetail = (j: Job) => get<JobDetail>(`/api/job/${encodeURIComponent(j.source)}/${encodeURIComponent(j.source_id)}`);
