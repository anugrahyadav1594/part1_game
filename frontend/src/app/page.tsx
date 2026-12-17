"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";

type Role = "PLAYER" | "DMAT" | "ADMIN";
const ROLES: { key: Role; label: string; idLabel: string; placeholder: string; hint: string }[] = [
  { key: "PLAYER", label: "Player", idLabel: "Player ID", placeholder: "P0001", hint: "Issued by the admin, e.g. P0001" },
  { key: "DMAT", label: "DMAT Operator", idLabel: "DMAT ID", placeholder: "D0001", hint: "Issued by the admin, e.g. D0001" },
  { key: "ADMIN", label: "Admin", idLabel: "Admin Email", placeholder: "admin@example.com", hint: "Competition administrator email" },
];

export default function LoginPage() {
  const router = useRouter();
  const [role, setRole] = useState<Role>("PLAYER");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const meta = ROLES.find((r) => r.key === role)!;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await api("/api/auth/login", { method: "POST", body: JSON.stringify({ role, identifier: identifier.trim(), password }) });
      const me = await api("/api/auth/me");
      router.push(me.role === "ADMIN" ? "/admin" : me.role === "DMAT" ? "/dmat" : "/player");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Login failed. Is the backend running?");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="min-h-screen flex items-center justify-center p-4">
      <div className="w-full max-w-md">
        <div className="text-center mb-6">
          <h1 className="text-2xl font-bold tracking-tight">News-Based Trading Competition</h1>
          <p className="text-sm text-slate-500 mt-1">Sign in with the ID your organiser issued you. There is no public registration.</p>
        </div>
        <form onSubmit={submit} className="card p-6 space-y-4">
          <div>
            <span className="label">I am a</span>
            <div className="grid grid-cols-3 gap-2">
              {ROLES.map((r) => (
                <button
                  key={r.key}
                  type="button"
                  onClick={() => { setRole(r.key); setError(""); }}
                  className={`btn ${role === r.key ? "btn-primary" : "btn-ghost"} w-full`}
                >
                  {r.label}
                </button>
              ))}
            </div>
          </div>
          <div>
            <label className="label" htmlFor="identifier">{meta.idLabel}</label>
            <input id="identifier" className="input" value={identifier} onChange={(e) => setIdentifier(e.target.value)}
              placeholder={meta.placeholder} autoComplete="username" required />
            <p className="text-xs text-slate-400 mt-1">{meta.hint}</p>
          </div>
          <div>
            <label className="label" htmlFor="password">Password</label>
            <input id="password" type="password" className="input" value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password" required />
          </div>
          {error && <div className="rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm px-3 py-2" role="alert">{error}</div>}
          <button type="submit" disabled={busy} className="btn btn-primary w-full py-2.5">
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
        <div className="card p-4 mt-4 text-xs text-slate-500 space-y-1">
          <p className="font-semibold text-slate-600">Demo accounts (local seed)</p>
          <p>Admin: <code>admin@example.com</code> / <code>Admin@123</code></p>
          <p>Player: <code>P0001</code>–<code>P0004</code> / <code>player123</code> &nbsp;·&nbsp; DMAT: <code>D0001</code>–<code>D0002</code> / <code>dmat123</code></p>
        </div>
      </div>
    </main>
  );
}
