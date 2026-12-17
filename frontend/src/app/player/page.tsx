"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, inr, fmtNum, useLiveUpdates, logoutToLogin } from "@/lib/api";

function useCountdown(targetIso: string | null) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 200);
    return () => clearInterval(t);
  }, []);
  if (!targetIso) return { seconds: 0, label: "—" };
  const ms = new Date(targetIso).getTime() - now;
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return { seconds, label: `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}` };
}

export default function PlayerPage() {
  const [profile, setProfile] = useState<any>(null);
  const [stocks, setStocks] = useState<any[]>([]);
  const [pending, setPending] = useState<any[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [p, s, pend] = await Promise.all([
        api("/api/player/profile"),
        api("/api/player/stocks"),
        api("/api/player/pending-confirmations"),
      ]);
      setProfile(p); setStocks(s); setPending(pend); setError("");
    } catch (e: any) {
      if (e?.status === 401) { window.location.href = "/"; return; }
      setError(e?.message || "Could not load your portfolio");
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);
  useLiveUpdates(refresh);
  // Fallback poll in case a socket drops: REST refetch always restores truth.
  useEffect(() => { const t = setInterval(refresh, 8000); return () => clearInterval(t); }, [refresh]);

  const current = pending[0] || null;
  const cd = useCountdown(current?.expires_at ?? null);
  useEffect(() => {
    if (current && cd.seconds === 0) refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cd.seconds]);

  async function respond(txId: number, action: "confirm" | "reject") {
    setBusy(true); setError("");
    try {
      await api(`/api/player/transactions/${txId}/${action}`, { method: "POST", body: "{}" });
    } catch (e: any) {
      setError(e?.message || "Could not complete that action");
    } finally {
      setBusy(false);
      refresh();
    }
  }

  const pnl = useMemo(() => Number(profile?.pnl ?? 0), [profile]);

  if (!profile) {
    return <main className="min-h-screen flex items-center justify-center text-slate-500 text-sm">{error || "Loading…"}</main>;
  }

  return (
    <main className="max-w-5xl mx-auto p-4 sm:p-6 space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">{profile.name}</h1>
          <p className="text-sm text-slate-500">
            Player ID <span className="font-semibold text-slate-700">{profile.public_user_id}</span>
            {profile.heat && <> · Heat {profile.heat.heat_number} · <span className={profile.heat.status === "ACTIVE" ? "text-emerald-600 font-semibold" : "text-slate-500"}>{profile.heat.status.replace("_", " ")}</span></>}
          </p>
        </div>
        <button className="btn btn-ghost" onClick={logoutToLogin}>Log out</button>
      </header>

      {error && <div className="rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm px-3 py-2" role="alert">{error}</div>}
      {profile.heat?.status !== "ACTIVE" && (
        <div className="rounded-lg bg-amber-50 border border-amber-200 text-amber-800 text-sm px-3 py-2">
          Trading is not active right now. Your portfolio below is the latest committed state.
        </div>
      )}

      <section className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="card p-4"><p className="label">Available Cash</p><p className="text-xl font-bold">{inr(profile.available_cash)}</p>
          {Number(profile.reserved_cash) > 0 && <p className="text-xs text-slate-400">incl. {inr(profile.reserved_cash)} reserved for pending trades</p>}</div>
        <div className="card p-4"><p className="label">Portfolio Value</p><p className="text-xl font-bold">{inr(profile.total_market_value)}</p></div>
        <div className="card p-4"><p className="label">Net Worth</p><p className="text-xl font-bold">{inr(profile.net_worth)}</p></div>
        <div className="card p-4"><p className="label">Total P&amp;L</p>
          <p className={`text-xl font-bold ${pnl > 0 ? "text-emerald-600" : pnl < 0 ? "text-red-600" : ""}`}>{inr(profile.pnl)}</p></div>
      </section>

      <section className="card overflow-hidden">
        <h2 className="px-4 py-3 font-semibold border-b border-slate-100">Your Holdings</h2>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead><tr><th>Stock</th><th className="text-right">Quantity</th><th className="text-right">LTP</th><th className="text-right">Market Value</th></tr></thead>
            <tbody>
              {(profile.holdings || []).map((h: any) => (
                <tr key={h.stock_id}>
                  <td className="font-medium">{h.name} <span className="text-slate-400">({h.symbol})</span></td>
                  <td className="text-right">{h.quantity}{h.reserved_quantity > 0 && <span className="text-xs text-amber-600"> ({h.reserved_quantity} pending)</span>}</td>
                  <td className="text-right">{inr(h.ltp)}</td>
                  <td className="text-right">{inr(h.market_value)}</td>
                </tr>
              ))}
              {(!profile.holdings || profile.holdings.length === 0) && <tr><td colSpan={4} className="text-slate-400">No holdings in the current heat yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card overflow-hidden">
        <h2 className="px-4 py-3 font-semibold border-b border-slate-100">Stock Prices</h2>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead><tr><th>Stock</th><th className="text-right">LTP</th></tr></thead>
            <tbody>
              {stocks.map((s: any) => (
                <tr key={s.stock_id}>
                  <td className="font-medium">{s.name} <span className="text-slate-400">({s.symbol})</span></td>
                  <td className="text-right font-semibold">{inr(s.ltp)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {current && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4" role="dialog" aria-modal="true" aria-label="Transaction confirmation">
          <div className="card w-full max-w-md p-6 shadow-xl">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-lg font-bold">Confirm transaction</h3>
                <p className="text-xs text-slate-400">{current.public_transaction_id}</p>
              </div>
              <div className={`text-right ${cd.seconds <= 10 ? "text-red-600" : "text-slate-700"}`}>
                <p className="text-2xl font-bold tabular-nums">{cd.label}</p>
                <p className="text-[11px] uppercase tracking-wide text-slate-400">remaining</p>
              </div>
            </div>
            <div className="h-1.5 rounded bg-slate-100 mt-3 mb-4 overflow-hidden">
              <div className="h-full bg-slate-900 transition-all" style={{ width: `${Math.min(100, (cd.seconds / 30) * 100)}%` }} />
            </div>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
              <dt className="text-slate-400">Stock</dt><dd className="font-medium text-right">{current.stock?.name} ({current.stock?.symbol})</dd>
              <dt className="text-slate-400">You are the</dt><dd className="font-semibold text-right">{current.my_role === "BUYER" ? "BUYER" : "SELLER"}</dd>
              <dt className="text-slate-400">Counterparty</dt><dd className="text-right">{current.my_role === "BUYER" ? `${current.seller?.name} (${current.seller?.public_user_id})` : `${current.buyer?.name} (${current.buyer?.public_user_id})`}</dd>
              <dt className="text-slate-400">Quantity</dt><dd className="font-medium text-right">{fmtNum(current.quantity).replace(/\.00$/, "")} shares</dd>
              <dt className="text-slate-400">Execution price</dt><dd className="font-medium text-right">{inr(current.execution_price)}</dd>
              <dt className="text-slate-400">Total amount</dt><dd className="font-bold text-right">{inr(current.total_amount)}</dd>
              <dt className="text-slate-400">Current LTP</dt><dd className="text-right">{inr(current.current_ltp)}</dd>
            </dl>
            {current.i_confirmed ? (
              <p className="mt-5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm px-3 py-2 text-center">
                You confirmed ✓ — waiting for the other player.
              </p>
            ) : (
              <div className="grid grid-cols-2 gap-3 mt-6">
                <button className="btn btn-red py-3" disabled={busy} onClick={() => respond(current.id, "reject")}>REJECT</button>
                <button className="btn btn-green py-3" disabled={busy || cd.seconds === 0} onClick={() => respond(current.id, "confirm")}>CONFIRM</button>
              </div>
            )}
            <p className="text-xs text-slate-400 text-center mt-3">Please check the price and quantity with the person next to you before confirming. This request expires automatically.</p>
          </div>
        </div>
      )}
      <p className="text-xs text-slate-400">Prices and balances update live. If this page lags, press refresh — the server state is always the truth.</p>
    </main>
  );
}
