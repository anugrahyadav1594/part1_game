"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, inr, fmtTime, useLiveUpdates, logoutToLogin } from "@/lib/api";

const STATUS_STYLES: Record<string, string> = {
  PENDING: "bg-amber-100 text-amber-800",
  CONFIRMED_BY_BUYER: "bg-sky-100 text-sky-800",
  CONFIRMED_BY_SELLER: "bg-sky-100 text-sky-800",
  CONFIRMED_BY_BOTH: "bg-sky-100 text-sky-800",
  EXECUTED: "bg-emerald-100 text-emerald-800",
  REJECTED: "bg-red-100 text-red-700",
  EXPIRED: "bg-slate-200 text-slate-600",
  CANCELLED: "bg-slate-200 text-slate-600",
  INVALIDATED: "bg-rose-100 text-rose-700",
};

export default function DmatPage() {
  const [me, setMe] = useState<any>(null);
  const [stocks, setStocks] = useState<any[]>([]);
  const [txs, setTxs] = useState<any[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [form, setForm] = useState({ buyer_id: "", seller_id: "", stock_id: "", quantity: "", execution_price: "" });
  const [checked, setChecked] = useState<any>(null);       // validate() result
  const [checkedFor, setCheckedFor] = useState("");        // fingerprint it belongs to
  const [idemKey, setIdemKey] = useState("");
  const [busy, setBusy] = useState(false);

  const fingerprint = useMemo(() => JSON.stringify(form), [form]);
  const checkFresh = !!checked && checkedFor === fingerprint && checked.valid;

  const refresh = useCallback(async () => {
    try {
      const [m, s, t] = await Promise.all([api("/api/dmat/me"), api("/api/dmat/stocks"), api("/api/dmat/transactions")]);
      setMe(m); setStocks(s); setTxs(t);
      setForm((f) => (f.stock_id ? f : { ...f, stock_id: s[0] ? String(s[0].stock_id) : "" }));
    } catch (e: any) {
      if (e?.status === 401) { window.location.href = "/"; return; }
      setError(e?.message || "Could not load");
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);
  useLiveUpdates(refresh);
  useEffect(() => { const t = setInterval(refresh, 8000); return () => clearInterval(t); }, [refresh]);

  const payload = () => ({
    buyer_id: form.buyer_id.trim(),
    seller_id: form.seller_id.trim(),
    stock_id: Number(form.stock_id),
    quantity: Number(form.quantity),
    execution_price: form.execution_price,
  });

  async function check() {
    setBusy(true); setError(""); setNotice("");
    try {
      const r = await api("/api/dmat/transactions/validate", { method: "POST", body: JSON.stringify(payload()) });
      setChecked(r); setCheckedFor(fingerprint);
      setIdemKey(crypto.randomUUID());
      if (!r.valid) setError("Availability check failed — see details below.");
    } catch (e: any) {
      setError(e?.message || "Check failed");
    } finally { setBusy(false); }
  }

  async function send() {
    setBusy(true); setError(""); setNotice("");
    try {
      const tx = await api("/api/dmat/transactions", { method: "POST", body: JSON.stringify({ ...payload(), idempotency_key: idemKey }) });
      setNotice(`${tx.public_transaction_id} sent — waiting for both players to confirm (30s).`);
      setChecked(null); setCheckedFor("");
      setForm((f) => ({ ...f, quantity: "", execution_price: "" }));
    } catch (e: any) {
      setError(e?.message || "Could not send confirmation");
    } finally { setBusy(false); refresh(); }
  }

  async function cancel(id: number) {
    setBusy(true); setError("");
    try { await api(`/api/dmat/transactions/${id}/cancel`, { method: "POST", body: "{}" }); }
    catch (e: any) { setError(e?.message || "Could not cancel"); }
    finally { setBusy(false); refresh(); }
  }

  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  if (!me) return <main className="min-h-screen flex items-center justify-center text-slate-500 text-sm">{error || "Loading…"}</main>;

  return (
    <main className="max-w-6xl mx-auto p-4 sm:p-6 space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">Execute Transaction</h1>
          <p className="text-sm text-slate-500">{me.name} · DMAT ID <span className="font-semibold text-slate-700">{me.public_user_id}</span></p>
        </div>
        <button className="btn btn-ghost" onClick={logoutToLogin}>Log out</button>
      </header>

      {error && <div className="rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm px-3 py-2" role="alert">{error}</div>}
      {notice && <div className="rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm px-3 py-2">{notice}</div>}

      <div className="grid lg:grid-cols-5 gap-5 items-start">
        <section className="card p-5 lg:col-span-3 space-y-4">
          <div className="grid sm:grid-cols-2 gap-4">
            <div><label className="label" htmlFor="buyer">Buyer ID</label>
              <input id="buyer" className="input" value={form.buyer_id} onChange={set("buyer_id")} placeholder="e.g. P0001" /></div>
            <div><label className="label" htmlFor="seller">Seller ID</label>
              <input id="seller" className="input" value={form.seller_id} onChange={set("seller_id")} placeholder="e.g. P0002" /></div>
            <div><label className="label" htmlFor="stock">Stock</label>
              <select id="stock" className="input" value={form.stock_id} onChange={set("stock_id")}>
                {stocks.map((s: any) => <option key={s.stock_id} value={s.stock_id}>{s.name} ({s.symbol}) — LTP {inr(s.ltp)}</option>)}
              </select></div>
            <div><label className="label" htmlFor="qty">Quantity</label>
              <input id="qty" className="input" type="number" min="1" step="1" value={form.quantity} onChange={set("quantity")} placeholder="10" /></div>
            <div className="sm:col-span-2"><label className="label" htmlFor="price">Execution Price (₹) — as agreed face-to-face</label>
              <input id="price" className="input" type="number" min="0.01" step="0.01" value={form.execution_price} onChange={set("execution_price")} placeholder="1005" /></div>
          </div>

          {checked && checkedFor === fingerprint && (
            <div className={`rounded-lg border px-3 py-2 text-sm ${checked.valid ? "bg-emerald-50 border-emerald-200 text-emerald-900" : "bg-red-50 border-red-200 text-red-800"}`}>
              {checked.valid ? (
                <p>✓ Available. Buyer <b>{checked.buyer?.name}</b> has {inr(checked.buyer?.available_cash)} available ·
                  Seller <b>{checked.seller?.name}</b> has {checked.seller?.available_shares} shares available ·
                  Total <b>{inr(checked.total_amount)}</b></p>
              ) : (
                <ul className="list-disc pl-4 space-y-0.5">{checked.errors.map((e: string, i: number) => <li key={i}>{e.replace(/^[A-Z_]+:\s*/, "")}</li>)}</ul>
              )}
            </div>
          )}
          {checked && checkedFor !== fingerprint && (
            <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">You changed the form — please CHECK AVAILABILITY again.</p>
          )}

          <div className="flex flex-wrap gap-3">
            <button className="btn btn-ghost px-5 py-2.5" disabled={busy} onClick={check}>CHECK AVAILABILITY</button>
            <button className="btn btn-green px-5 py-2.5 flex-1" disabled={busy || !checkFresh} onClick={send}>SEND CONFIRMATION</button>
          </div>
          <p className="text-xs text-slate-400">Both players must confirm on their screens within 30 seconds. Sending reserves the buyer&apos;s cash and the seller&apos;s shares until the request executes, is rejected, expires, or is cancelled.</p>

          <div>
            <h3 className="font-semibold text-sm mb-2">Your recent transactions</h3>
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead><tr><th>Tx</th><th>Buyer → Seller</th><th>Stock</th><th className="text-right">Qty × Price</th><th>Status</th><th></th></tr></thead>
                <tbody>
                  {txs.slice(0, 10).map((t: any) => (
                    <tr key={t.id}>
                      <td className="font-medium whitespace-nowrap">{t.public_transaction_id}<br /><span className="text-xs text-slate-400 font-normal">{fmtTime(t.created_at)}</span></td>
                      <td className="text-xs">{t.buyer?.public_user_id} → {t.seller?.public_user_id}</td>
                      <td>{t.stock?.symbol}</td>
                      <td className="text-right text-xs">{t.quantity} × {inr(t.execution_price)}<br />= {inr(t.total_amount)}</td>
                      <td><span className={`inline-block rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATUS_STYLES[t.status] || "bg-slate-100"}`}>{t.status.replace(/_/g, " ")}</span></td>
                      <td className="text-right">{["PENDING", "CONFIRMED_BY_BUYER", "CONFIRMED_BY_SELLER", "CONFIRMED_BY_BOTH"].includes(t.status) &&
                        <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => cancel(t.id)}>Cancel</button>}</td>
                    </tr>
                  ))}
                  {txs.length === 0 && <tr><td colSpan={6} className="text-slate-400">No transactions yet.</td></tr>}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        <section className="card overflow-hidden lg:col-span-2">
          <h2 className="px-4 py-3 font-semibold border-b border-slate-100">Stock Prices</h2>
          <table className="w-full">
            <thead><tr><th>Stock</th><th className="text-right">LTP</th></tr></thead>
            <tbody>
              {stocks.map((s: any) => (
                <tr key={s.stock_id}><td className="font-medium">{s.name} <span className="text-slate-400">({s.symbol})</span></td>
                  <td className="text-right font-semibold">{inr(s.ltp)}</td></tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>
    </main>
  );
}
