import { useEffect, useState } from "react";

export type AuthState =
  | { status: "loading" }
  | { status: "signedout" }
  | { status: "ok"; username: string };

type StoredSession = { token: string; username: string; exp: number };

const SESSION_KEY = "jc_session_v1";

function readSession(): StoredSession | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const s = JSON.parse(raw) as StoredSession;
    if (!s?.token || !s?.username || !s?.exp || s.exp * 1000 <= Date.now()) {
      localStorage.removeItem(SESSION_KEY);
      return null;
    }
    return s;
  } catch {
    localStorage.removeItem(SESSION_KEY);
    return null;
  }
}

/** Token cho Authorization header; null khi chưa đăng nhập / hết hạn. */
export function authToken(): string | null {
  return readSession()?.token ?? null;
}

/** Đăng nhập username/password, lưu JWT nội bộ 12h. */
export async function login(
  username: string,
  password: string,
): Promise<StoredSession> {
  const r = await fetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!r.ok) {
    let detail = "";
    try {
      detail = String((await r.json())?.detail || "");
    } catch {
      /* body không phải JSON */
    }
    throw new Error(detail || "Sai tài khoản hoặc mật khẩu");
  }
  const data = (await r.json()) as StoredSession;
  if (!data?.token || !data?.username || !data?.exp) {
    throw new Error("Phản hồi đăng nhập không hợp lệ");
  }
  localStorage.setItem(SESSION_KEY, JSON.stringify(data));
  window.dispatchEvent(new Event("jc-auth"));
  return data;
}

export function signOut(): void {
  localStorage.removeItem(SESSION_KEY);
  window.dispatchEvent(new Event("jc-auth"));
}

export function useAuth() {
  const [state, setState] = useState<AuthState>({ status: "loading" });

  useEffect(() => {
    const classify = () => {
      const s = readSession();
      setState(s ? { status: "ok", username: s.username } : { status: "signedout" });
    };
    classify();
    const onAuth = () => classify();
    const onStorage = (e: StorageEvent) => {
      if (e.key === SESSION_KEY) classify();
    };
    window.addEventListener("jc-auth", onAuth);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("jc-auth", onAuth);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  return { state, signOut };
}
