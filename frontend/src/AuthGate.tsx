import { useState, type FormEvent, type ReactNode } from "react";
import { login, useAuth } from "./auth";
import Logo from "./Logo";
import { useT } from "./i18n";

export default function AuthGate({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const t = useT();

  if (state.status === "loading") {
    return (
      <Shell>
        <Logo size={64} className="animate-[pulse_1.6s_ease-in-out_infinite]" />
        <p className="mt-4 font-mono text-xs text-faint">{t("Loading…")}</p>
      </Shell>
    );
  }

  if (state.status === "signedout") {
    return (
      <Shell>
        <Card>
          <LogoMark />
          <p className="font-mono text-[11px] tracking-[0.18em] text-mute font-medium flex items-center gap-2">
            <span className="w-1.5 h-1.5 rounded-full bg-peri inline-block" aria-hidden />
            {t("PRIVATE · INVITED ACCOUNTS ONLY")}
          </p>
          <h1 className="mt-3 text-[28px] font-extrabold tracking-tight leading-[1.1]">
            {t("Sign in to open the job")} <em className="accent-italic">{t("queue")}</em>.
          </h1>
          <p className="mt-3 text-slate text-[14px] leading-relaxed">
            {t("This job-hunting dashboard is yours — sign in to continue.")}
          </p>
          <LoginForm />
          <p className="mt-4 font-mono text-[11px] text-faint text-center">
            {t("session issued by Job Hunt API · 1 account")}
          </p>
        </Card>
      </Shell>
    );
  }

  return <>{children}</>;
}

function LoginForm() {
  const t = useT();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password);
    } catch (err) {
      setError((err as Error).message || t("Wrong username or password."));
      setBusy(false);
    }
  };

  return (
    <form onSubmit={onSubmit} className="mt-6 w-full space-y-3 text-left">
      <label className="block">
        <span className="font-mono text-[10px] tracking-[0.16em] text-mute">
          {t("Username")}
        </span>
        <input
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoComplete="username"
          autoFocus
          required
          className="mt-1 w-full rounded-xl border border-line-deep bg-white px-3 py-2.5 text-[14px] text-ink outline-none focus:border-navy"
        />
      </label>
      <label className="block">
        <span className="font-mono text-[10px] tracking-[0.16em] text-mute">
          {t("Password")}
        </span>
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          required
          className="mt-1 w-full rounded-xl border border-line-deep bg-white px-3 py-2.5 text-[14px] text-ink outline-none focus:border-navy"
        />
      </label>
      {error && (
        <p className="font-mono text-[11px] text-coral leading-relaxed">{error}</p>
      )}
      <button
        type="submit"
        disabled={busy}
        className="w-full rounded-full bg-navy text-white px-6 py-3 font-bold text-[14px] disabled:opacity-60 press-hard"
      >
        {busy ? t("Signing in…") : t("Sign in")}
      </button>
    </form>
  );
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen paper-bg text-ink flex items-center justify-center px-4">
      <div className="flex flex-col items-center">{children}</div>
    </div>
  );
}

function Card({ children }: { children: ReactNode }) {
  return (
    <div className="soft-card rounded-3xl px-7 py-9 sm:px-10 w-full max-w-[400px] mt-8 flex flex-col items-center text-center">
      {children}
    </div>
  );
}

function LogoMark() {
  return (
    <div className="flex items-center gap-3 mb-5">
      <Logo size={44} />
      <span className="font-extrabold tracking-tight text-[19px]">Job Hunt</span>
    </div>
  );
}
