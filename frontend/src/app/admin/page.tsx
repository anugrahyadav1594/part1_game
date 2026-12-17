"use client";
import { useCallback, useEffect, useState } from "react";
import { api, inr, fmtTime, useLiveUpdates, logoutToLogin } from "@/lib/api";

type Tab = "overview" | "players" | "dmats" | "stocks" | "leaderboard" | "transactions" | "audit";
const TABS: { key: Tab; label: string }[] = [
  { key: "overview", label: "Competition" },
  { key: "players", label: "Players" },
  { key: "dmats", label: "DMATs" },
  { key: "stocks", label: "Stocks" },
  { key: "leaderboard", label: "Leaderboard" },
  { key: "transactions", label: "Transactions" },
  { key: "audit", label: "Audit Log" },
];
const TX_STATUSES = ["", "PENDING", "CONFIRMED_BY_BUYER", "CONFIRMED_BY_SELLER", "CONFIRMED_BY_BOTH", "EXECUTED", "REJECTED", "EXPIRED", "CANCELLED", "INVALIDATED"];

export default function AdminPage() {
  const [tab, setTab] = useState<Tab>("overview");
  const [me, setMe] = useState<any>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [tick, setTick] = useState(0);
  const bump = useCallback(() => setTick((t) => t + 1), []);

  // --- re-authentication modal state ---
  const [reauth, setReauth] = useState<{ scope: string; title: string; run: (token: string) => Promise<void> } | null>(null);
  const [reauthEmail, setReauthEmail] = useState("");
  const [reauthPw, setReauthPw] = useState("");
  const [reauthBusy, setReauthBusy] = useState(false);

  const sensitive = (scope: string, title: string, run: (token: string) => Promise<void>) => {
    setReauth({ scope, title, run });
    setReauthPw("");
    setError("");
  };

  async function submitReauth(e: React.FormEvent) {
    e.preventDefault();
    if (!reauth) return;
    setReauthBusy(true); setError("");
    try {
      const r = await api("/api/admin/reauth", { method: "POST", body: JSON.stringify({ email: reauthEmail, password: reauthPw, scope: reauth.scope }) });
      const run = reauth.run;
      setReauth(null);
      await run(r.reauth_token);
      bump();
    } catch (err: any) {
      setError(err?.message || "Re-authentication failed");
      if (err?.status === 401) {
        // keep modal open so admin can retry the password
        setReauthBusy(false);
        return;
      }
    } finally { setReauthBusy(false); }
  }

  useEffect(() => {
    (async () => {
      try {
        const m = await api("/api/auth/me");
        if (m.role !== "ADMIN") { window.location.href = "/"; return; }
        setMe(m); setReauthEmail(m.email || "");
      } catch { window.location.href = "/"; }
    })();
  }, []);

  useLiveUpdates(bump);
  useEffect(() => { const t = setInterval(bump, 12000); return () => clearInterval(t); }, [bump]);

  const flash = (msg: string) => { setNotice(msg); setError(""); bump(); };
  const fail = (e: any) => setError(e?.message || "Action failed");

  if (!me) return <main className="min-h-screen flex items-center justify-center text-slate-500 text-sm">Loading admin…</main>;

  return (
    <main className="max-w-7xl mx-auto p-4 sm:p-6 space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">Admin Dashboard</h1>
          <p className="text-sm text-slate-500">{me.name} · {me.email}</p>
        </div>
        <div className="flex gap-2">
          <button className="btn btn-ghost" onClick={bump}>Refresh</button>
          <button className="btn btn-ghost" onClick={logoutToLogin}>Log out</button>
        </div>
      </header>

      {error && <div className="rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm px-3 py-2" role="alert">{error}</div>}
      {notice && <div className="rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm px-3 py-2">{notice}</div>}

      <nav className="flex flex-wrap gap-1.5" aria-label="Admin sections">
        {TABS.map((t) => (
          <button key={t.key} onClick={() => setTab(t.key)} className={`btn ${tab === t.key ? "btn-primary" : "btn-ghost"}`}>{t.label}</button>
        ))}
      </nav>

      {tab === "overview" && <Overview tick={tick} flash={flash} fail={fail} />}
      {tab === "players" && <Players tick={tick} flash={flash} fail={fail} sensitive={sensitive} />}
      {tab === "dmats" && <Dmats tick={tick} flash={flash} fail={fail} sensitive={sensitive} />}
      {tab === "stocks" && <Stocks tick={tick} flash={flash} fail={fail} sensitive={sensitive} />}
      {tab === "leaderboard" && <Leaderboard tick={tick} />}
      {tab === "transactions" && <Transactions tick={tick} />}
      {tab === "audit" && <Audit tick={tick} />}

      {reauth && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4" role="dialog" aria-modal="true">
          <form onSubmit={submitReauth} className="card w-full max-w-sm p-6 space-y-3 shadow-xl">
            <h3 className="font-bold">Re-authentication required</h3>
            <p className="text-sm text-slate-500">{reauth.title}. Enter your admin credentials — the backend issues a single-use, short-lived token for this one operation.</p>
            <div><label className="label">Admin email</label>
              <input className="input" value={reauthEmail} onChange={(e) => setReauthEmail(e.target.value)} required /></div>
            <div><label className="label">Admin password</label>
              <input className="input" type="password" value={reauthPw} onChange={(e) => setReauthPw(e.target.value)} required autoFocus /></div>
            <div className="flex gap-2 pt-1">
              <button type="button" className="btn btn-ghost flex-1" onClick={() => setReauth(null)}>Cancel</button>
              <button type="submit" className="btn btn-primary flex-1" disabled={reauthBusy}>{reauthBusy ? "Verifying…" : "Verify & continue"}</button>
            </div>
          </form>
        </div>
      )}
    </main>
  );
}

type Ctx = { flash: (m: string) => void; fail: (e: any) => void; sensitive: (s: string, t: string, r: (tok: string) => Promise<void>) => void };

function Overview({ tick, flash, fail }: { tick: number } & Pick<Ctx, "flash" | "fail">) {
  const [ov, setOv] = useState<any>(null);
  const [heats, setHeats] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { setOv(await api("/api/admin/overview")); setHeats(await api("/api/admin/heats")); }
    catch (e) { fail(e); }
  }, []); // eslint-disable-line
  useEffect(() => { load(); }, [tick]); // eslint-disable-line

  async function act(path: string, msg: string) {
    if (!window.confirm(msg + "?")) return;
    setBusy(true);
    try { await api(path, { method: "POST", body: "{}" }); flash(msg + " — done"); }
    catch (e) { fail(e); }
    finally { setBusy(false); load(); }
  }
  const latest = heats[heats.length - 1];

  return (
    <div className="space-y-4">
      <section className="grid grid-cols-3 gap-3">
        <div className="card p-4"><p className="label">Players</p><p className="text-2xl font-bold">{ov?.players ?? "—"}</p></div>
        <div className="card p-4"><p className="label">DMAT Operators</p><p className="text-2xl font-bold">{ov?.dmats ?? "—"}</p></div>
        <div className="card p-4"><p className="label">Pending Transactions</p><p className="text-2xl font-bold">{ov?.pending_transactions ?? "—"}</p></div>
      </section>
      <section className="card p-5 space-y-3">
        <h2 className="font-semibold">Competition Control</h2>
        <p className="text-sm text-slate-500">
          Current heat: {ov?.current_heat ? <>#{ov.current_heat.heat_number} — <b>{ov.current_heat.status.replace("_", " ")}</b></> : "none initialized"}
          {" "}· Initial allocation per player: ₹5,00,000 cash + 100 shares of each stock at ₹1,000.
        </p>
        <div className="flex flex-wrap gap-2">
          <button className="btn btn-primary" disabled={busy} onClick={() => act("/api/admin/heats", "Initialize a new heat (fresh allocations for every player)")}>INITIALIZE HEAT</button>
          {latest?.status === "NOT_STARTED" &&
            <button className="btn btn-green" disabled={busy} onClick={() => act(`/api/admin/heats/${latest.id}/start`, `Start trading in heat ${latest.heat_number}`)}>START TRADING</button>}
          {latest?.status === "ACTIVE" &&
            <button className="btn btn-red" disabled={busy} onClick={() => act(`/api/admin/heats/${latest.id}/stop`, "Stop trading, cancel all pending requests and complete this heat")}>STOP TRADING</button>}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead><tr><th>Heat</th><th>Status</th><th>Started</th><th>Ended</th><th className="text-right">Players</th><th className="text-right">Transactions</th><th>Actions</th></tr></thead>
            <tbody>
              {heats.map((h: any) => (
                <tr key={h.id}>
                  <td className="font-medium">#{h.heat_number}</td><td>{h.status.replace("_", " ")}</td>
                  <td className="text-xs">{fmtTime(h.started_at)}</td><td className="text-xs">{fmtTime(h.ended_at)}</td>
                  <td className="text-right">{h.players_allocated}</td><td className="text-right">{h.transactions}</td>
                  <td className="whitespace-nowrap">
                    {h.status === "NOT_STARTED" && <button className="btn btn-green btn-sm mr-1" disabled={busy} onClick={() => act(`/api/admin/heats/${h.id}/start`, `Start heat ${h.heat_number}`)}>Start</button>}
                    {h.status === "ACTIVE" && <button className="btn btn-red btn-sm mr-1" disabled={busy} onClick={() => act(`/api/admin/heats/${h.id}/stop`, `Stop heat ${h.heat_number} (cancels pending)`)}>Stop</button>}
                    {h.status === "NOT_STARTED" && <button className="btn btn-ghost btn-sm" disabled={busy}
                      onClick={async () => { try { await api(`/api/admin/heats/${h.id}/initialize`, { method: "POST", body: "{}" }); flash("Heat initialized (idempotent)"); load(); } catch (e) { fail(e); } }}>Re-initialize</button>}
                  </td>
                </tr>
              ))}
              {heats.length === 0 && <tr><td colSpan={7} className="text-slate-400">No heats yet — initialize one to allocate portfolios.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function Players({ tick, flash, fail, sensitive }: { tick: number } & Ctx) {
  const [items, setItems] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [name, setName] = useState(""); const [pw, setPw] = useState("");
  const [selected, setSelected] = useState<any>(null);
  const [cashDelta, setCashDelta] = useState(""); const [qtyNew, setQtyNew] = useState(""); const [adjStock, setAdjStock] = useState("");
  const [reason, setReason] = useState("");
  const [stocks, setStocks] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await api(`/api/admin/players?q=${encodeURIComponent(q)}&page=${page}&limit=25`);
      setItems(r.items); setTotal(r.total);
      if (selected) { const d = await api(`/api/admin/players/${selected.id}`); setSelected(d); }
    } catch (e) { fail(e); }
  }, [q, page]); // eslint-disable-line
  useEffect(() => { load(); }, [tick, load]); // eslint-disable-line
  useEffect(() => { api("/api/admin/stocks").then(setStocks).catch(() => {}); }, [tick]); // eslint-disable-line

  async function create(e: React.FormEvent) {
    e.preventDefault(); setBusy(true);
    try {
      const u = await api("/api/admin/players", { method: "POST", body: JSON.stringify({ name, password: pw }) });
      flash(`Player created: ${u.public_user_id} (${u.name})`); setName(""); setPw("");
    } catch (err) { fail(err); } finally { setBusy(false); load(); }
  }

  const needReason = () => { if (reason.trim().length < 3) { fail(new Error("Please give a reason (at least 3 characters) for this adjustment.")); return false; } return true; };

  return (
    <div className="space-y-4">
      <form onSubmit={create} className="card p-4 flex flex-wrap items-end gap-3">
        <div className="flex-1 min-w-[180px]"><label className="label">New player name</label>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} required placeholder="Full name" /></div>
        <div className="flex-1 min-w-[180px]"><label className="label">Assign password</label>
          <input className="input" value={pw} onChange={(e) => setPw(e.target.value)} required type="text" placeholder="Min 6 characters" /></div>
        <button className="btn btn-primary" disabled={busy}>Create Player</button>
      </form>

      <section className="card overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-100 flex flex-wrap gap-2 items-center justify-between">
          <h2 className="font-semibold">Players ({total})</h2>
          <input className="input !w-56" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="Search name or ID…" />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead><tr><th>Player ID</th><th>Name</th><th>Status</th><th className="text-right">Available Cash</th><th className="text-right">Net Worth</th><th className="text-right">P&amp;L</th><th>Actions</th></tr></thead>
            <tbody>
              {items.map((p: any) => (
                <tr key={p.id} className={selected?.id === p.id ? "bg-slate-50" : ""}>
                  <td className="font-medium">{p.public_user_id}</td><td>{p.name}</td>
                  <td>{p.status === "ACTIVE" ? <span className="text-emerald-600 font-semibold">ACTIVE</span> : <span className="text-red-600 font-semibold">{p.status}</span>}</td>
                  <td className="text-right">{inr(p.available_cash)}</td><td className="text-right font-medium">{inr(p.net_worth)}</td>
                  <td className={`text-right ${Number(p.pnl) > 0 ? "text-emerald-600" : Number(p.pnl) < 0 ? "text-red-600" : ""}`}>{inr(p.pnl)}</td>
                  <td className="whitespace-nowrap">
                    <button className="btn btn-ghost btn-sm mr-1" onClick={async () => { try { setSelected(await api(`/api/admin/players/${p.id}`)); } catch (e) { fail(e); } }}>View</button>
                    {p.status === "ACTIVE" ? (
                      <button className="btn btn-red btn-sm mr-1" onClick={() => sensitive(`freeze:${p.id}`, `Freeze ${p.public_user_id}`, async (tok) => {
                        await api(`/api/admin/players/${p.id}/freeze`, { method: "POST", body: JSON.stringify({ reauth_token: tok, reason: reason || "Frozen from admin dashboard" }) });
                        flash(`${p.public_user_id} frozen; pending transactions cancelled`); load();
                      })}>Freeze</button>
                    ) : (
                      <button className="btn btn-green btn-sm mr-1" onClick={() => sensitive(`unfreeze:${p.id}`, `Unfreeze ${p.public_user_id}`, async (tok) => {
                        await api(`/api/admin/players/${p.id}/unfreeze`, { method: "POST", body: JSON.stringify({ reauth_token: tok, reason: reason || "Unfrozen from admin dashboard" }) });
                        flash(`${p.public_user_id} unfrozen`); load();
                      })}>Unfreeze</button>
                    )}
                  </td>
                </tr>
              ))}
              {items.length === 0 && <tr><td colSpan={7} className="text-slate-400">No players found.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="px-4 py-2 flex gap-2 items-center text-sm text-slate-500">
          <button className="btn btn-ghost btn-sm" disabled={page <= 1} onClick={() => setPage((x) => x - 1)}>Prev</button>
          <span>Page {page}</span>
          <button className="btn btn-ghost btn-sm" disabled={page * 25 >= total} onClick={() => setPage((x) => x + 1)}>Next</button>
        </div>
      </section>

      {selected && (
        <section className="card p-5 space-y-4">
          <div className="flex flex-wrap justify-between gap-2">
            <h3 className="font-semibold">{selected.public_user_id} — {selected.name} <span className="text-slate-400 font-normal">({selected.status})</span></h3>
            <button className="btn btn-ghost btn-sm" onClick={() => setSelected(null)}>Close</button>
          </div>
          {selected.portfolio ? (
            <>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
                <div><p className="label">Available Cash</p><p className="font-bold">{inr(selected.portfolio.available_cash)}</p></div>
                <div><p className="label">Reserved Cash</p><p className="font-bold">{inr(selected.portfolio.reserved_cash)}</p></div>
                <div><p className="label">Net Worth</p><p className="font-bold">{inr(selected.portfolio.net_worth)}</p></div>
                <div><p className="label">P&amp;L</p><p className="font-bold">{inr(selected.portfolio.pnl)}</p></div>
              </div>
              <table className="w-full">
                <thead><tr><th>Stock</th><th className="text-right">Qty</th><th className="text-right">Reserved</th><th className="text-right">LTP</th><th className="text-right">Value</th></tr></thead>
                <tbody>{selected.portfolio.holdings.map((h: any) => (
                  <tr key={h.stock_id}><td>{h.symbol}</td><td className="text-right">{h.quantity}</td><td className="text-right">{h.reserved_quantity}</td>
                    <td className="text-right">{inr(h.ltp)}</td><td className="text-right">{inr(h.market_value)}</td></tr>))}
                </tbody>
              </table>

              <div className="border-t border-slate-100 pt-4 space-y-3">
                <p className="text-xs text-slate-400">Financial adjustments require re-authentication and a reason, and cannot go below reserved cash/shares.</p>
                <div className="flex flex-wrap items-end gap-3">
                  <div><label className="label">Cash delta (₹, can be negative)</label>
                    <input className="input !w-44" value={cashDelta} onChange={(e) => setCashDelta(e.target.value)} placeholder="+10000" /></div>
                  <div><label className="label">Reason (required)</label>
                    <input className="input !w-56" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. organiser correction" /></div>
                  <button className="btn btn-primary" onClick={() => {
                    if (!needReason()) return;
                    const rsn = reason; const d = cashDelta;
                    sensitive(`cash:${selected.id}`, `Adjust cash for ${selected.public_user_id} by ${d}`, async (tok) => {
                      await api("/api/admin/adjustments/cash", { method: "POST", body: JSON.stringify({ player_id: selected.id, reauth_token: tok, reason: rsn, delta: d }) });
                      flash("Cash adjusted"); load();
                    });
                  }}>Adjust Cash</button>
                </div>
                <div className="flex flex-wrap items-end gap-3">
                  <div><label className="label">Stock</label>
                    <select className="input !w-44" value={adjStock} onChange={(e) => setAdjStock(e.target.value)}>
                      <option value="">Select…</option>
                      {stocks.map((s: any) => <option key={s.id} value={s.id}>{s.symbol}</option>)}
                    </select></div>
                  <div><label className="label">New total quantity</label>
                    <input className="input !w-40" value={qtyNew} onChange={(e) => setQtyNew(e.target.value)} placeholder="100" /></div>
                  <button className="btn btn-primary" onClick={() => {
                    if (!needReason() || !adjStock) { fail(new Error("Select a stock and give a reason.")); return; }
                    const rsn = reason; const sid = Number(adjStock); const nq = Number(qtyNew);
                    sensitive(`holdings:${selected.id}:${sid}`, `Set holding quantity to ${nq}`, async (tok) => {
                      await api("/api/admin/adjustments/holdings", { method: "POST", body: JSON.stringify({ player_id: selected.id, stock_id: sid, reauth_token: tok, reason: rsn, new_total_quantity: nq }) });
                      flash("Holdings adjusted"); load();
                    });
                  }}>Adjust Holdings</button>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button className="btn btn-ghost" onClick={() => {
                    const np = window.prompt(`New password for ${selected.public_user_id}:`);
                    if (!np) return;
                    sensitive(`password_reset_player:${selected.id}`, `Reset password for ${selected.public_user_id}`, async (tok) => {
                      await api(`/api/admin/players/${selected.id}/reset-password`, { method: "POST", body: JSON.stringify({ reauth_token: tok, new_password: np }) });
                      flash("Password reset; existing sessions revoked"); load();
                    });
                  }}>Reset Password</button>
                  <button className="btn btn-ghost" onClick={() => sensitive(`terminate_session:${selected.id}`, `Terminate all sessions for ${selected.public_user_id}`, async (tok) => {
                    await api(`/api/admin/players/${selected.id}/terminate-session`, { method: "POST", body: JSON.stringify({ reauth_token: tok, reason: "Terminated from admin dashboard" }) });
                    flash("Sessions terminated — player can log in again"); load();
                  })}>Terminate Sessions</button>
                </div>
              </div>
            </>
          ) : <p className="text-sm text-slate-400">No portfolio in the current heat.</p>}
        </section>
      )}
    </div>
  );
}

function Dmats({ tick, flash, fail, sensitive }: { tick: number } & Ctx) {
  const [items, setItems] = useState<any[]>([]);
  const [name, setName] = useState(""); const [pw, setPw] = useState("");
  const load = useCallback(async () => { try { setItems(await api("/api/admin/dmats")); } catch (e) { fail(e); } }, []); // eslint-disable-line
  useEffect(() => { load(); }, [tick, load]); // eslint-disable-line

  async function create(e: React.FormEvent) {
    e.preventDefault();
    try { const u = await api("/api/admin/dmats", { method: "POST", body: JSON.stringify({ name, password: pw }) }); flash(`DMAT created: ${u.public_user_id}`); setName(""); setPw(""); }
    catch (err) { fail(err); } finally { load(); }
  }
  return (
    <div className="space-y-4">
      <form onSubmit={create} className="card p-4 flex flex-wrap items-end gap-3">
        <div className="flex-1 min-w-[180px]"><label className="label">New DMAT name</label>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} required /></div>
        <div className="flex-1 min-w-[180px]"><label className="label">Assign password</label>
          <input className="input" value={pw} onChange={(e) => setPw(e.target.value)} required placeholder="Min 6 characters" /></div>
        <button className="btn btn-primary">Create DMAT</button>
      </form>
      <section className="card overflow-hidden">
        <table className="w-full">
          <thead><tr><th>DMAT ID</th><th>Name</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            {items.map((d: any) => (
              <tr key={d.id}>
                <td className="font-medium">{d.public_user_id}</td><td>{d.name}</td>
                <td>{d.status === "ACTIVE" ? <span className="text-emerald-600 font-semibold">ACTIVE</span> : <span className="text-red-600 font-semibold">{d.status}</span>}</td>
                <td className="whitespace-nowrap">
                  {d.status === "ACTIVE" ? (
                    <button className="btn btn-red btn-sm mr-1" onClick={() => sensitive(`dmat_status:${d.id}`, `Deactivate ${d.public_user_id}`, async (tok) => {
                      await api(`/api/admin/dmats/${d.id}/deactivate`, { method: "POST", body: JSON.stringify({ reauth_token: tok }) }); flash("DMAT deactivated"); load();
                    })}>Deactivate</button>
                  ) : (
                    <button className="btn btn-green btn-sm mr-1" onClick={() => sensitive(`dmat_status:${d.id}`, `Activate ${d.public_user_id}`, async (tok) => {
                      await api(`/api/admin/dmats/${d.id}/activate`, { method: "POST", body: JSON.stringify({ reauth_token: tok }) }); flash("DMAT activated"); load();
                    })}>Activate</button>
                  )}
                  <button className="btn btn-ghost btn-sm" onClick={() => {
                    const np = window.prompt(`New password for ${d.public_user_id}:`); if (!np) return;
                    sensitive(`password_reset_dmat:${d.id}`, `Reset password for ${d.public_user_id}`, async (tok) => {
                      await api(`/api/admin/dmats/${d.id}/reset-password`, { method: "POST", body: JSON.stringify({ reauth_token: tok, new_password: np }) }); flash("DMAT password reset"); load();
                    });
                  }}>Reset Password</button>
                </td>
              </tr>
            ))}
            {items.length === 0 && <tr><td colSpan={4} className="text-slate-400">No DMAT operators yet.</td></tr>}
          </tbody>
        </table>
      </section>
    </div>
  );
}

function Stocks({ tick, flash, fail, sensitive }: { tick: number } & Ctx) {
  const [items, setItems] = useState<any[]>([]);
  const [sym, setSym] = useState(""); const [nm, setNm] = useState("");
  const [ltpStock, setLtpStock] = useState(""); const [ltpNew, setLtpNew] = useState(""); const [ltpReason, setLtpReason] = useState("");
  const load = useCallback(async () => { try { setItems(await api("/api/admin/stocks")); } catch (e) { fail(e); } }, []); // eslint-disable-line
  useEffect(() => { load(); }, [tick, load]); // eslint-disable-line

  async function create(e: React.FormEvent) {
    e.preventDefault();
    try { await api("/api/admin/stocks", { method: "POST", body: JSON.stringify({ symbol: sym, name: nm, status: "ACTIVE" }) }); flash("Stock created at ₹1,000 reference"); setSym(""); setNm(""); }
    catch (err) { fail(err); } finally { load(); }
  }
  return (
    <div className="space-y-4">
      <section className="card overflow-hidden">
        <table className="w-full">
          <thead><tr><th>Symbol</th><th>Name</th><th>Status</th><th className="text-right">Reference</th><th className="text-right">Current LTP</th></tr></thead>
          <tbody>
            {items.map((s: any) => (
              <tr key={s.id}><td className="font-medium">{s.symbol}</td><td>{s.name}</td><td>{s.status}</td>
                <td className="text-right">{inr(s.reference_price)}</td><td className="text-right font-semibold">{s.current_ltp ? inr(s.current_ltp) : "—"}</td></tr>
            ))}
          </tbody>
        </table>
        <p className="px-4 py-2 text-xs text-slate-400 border-t border-slate-100">The stock universe is fixed once a heat has started; new stocks can only be configured before the first start.</p>
      </section>
      <form onSubmit={create} className="card p-4 flex flex-wrap items-end gap-3">
        <div><label className="label">Symbol</label><input className="input !w-32" value={sym} onChange={(e) => setSym(e.target.value)} required placeholder="ZETA" /></div>
        <div className="flex-1 min-w-[180px]"><label className="label">Name</label><input className="input" value={nm} onChange={(e) => setNm(e.target.value)} required /></div>
        <button className="btn btn-primary">Add Stock</button>
      </form>
      <section className="card p-4 space-y-2">
        <h3 className="font-semibold text-sm">Adjust LTP (current heat)</h3>
        <p className="text-xs text-slate-400">Pending requests for that stock will be invalidated safely (reservations released). Requires re-authentication + reason.</p>
        <div className="flex flex-wrap items-end gap-3">
          <div><label className="label">Stock</label>
            <select className="input !w-44" value={ltpStock} onChange={(e) => setLtpStock(e.target.value)}>
              <option value="">Select…</option>{items.map((s: any) => <option key={s.id} value={s.id}>{s.symbol}</option>)}
            </select></div>
          <div><label className="label">New LTP (₹)</label><input className="input !w-36" value={ltpNew} onChange={(e) => setLtpNew(e.target.value)} placeholder="1050" /></div>
          <div><label className="label">Reason</label><input className="input !w-56" value={ltpReason} onChange={(e) => setLtpReason(e.target.value)} placeholder="e.g. news announcement" /></div>
          <button className="btn btn-primary" onClick={() => {
            if (!ltpStock || !ltpNew || ltpReason.trim().length < 3) { fail(new Error("Select a stock, new LTP and a reason (min 3 chars).")); return; }
            const sid = Number(ltpStock); const rsn = ltpReason; const nl = ltpNew;
            sensitive(`ltp:${sid}`, `Set LTP to ₹${nl}`, async (tok) => {
              await api("/api/admin/adjustments/ltp", { method: "POST", body: JSON.stringify({ stock_id: sid, reauth_token: tok, reason: rsn, new_ltp: nl }) });
              flash("LTP updated"); load();
            });
          }}>Adjust LTP</button>
        </div>
      </section>
    </div>
  );
}

function Leaderboard({ tick }: { tick: number }) {
  const [data, setData] = useState<any>(null);
  useEffect(() => { api("/api/admin/leaderboard").then(setData).catch(() => {}); }, [tick]);
  return (
    <section className="card overflow-hidden">
      <h2 className="px-4 py-3 font-semibold border-b border-slate-100">
        Leaderboard {data?.heat && <span className="text-slate-400 font-normal text-sm">· Heat {data.heat.heat_number} ({data.heat.status.replace("_", " ")})</span>}
      </h2>
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead><tr><th>Rank</th><th>Player ID</th><th>Name</th><th className="text-right">Available Cash</th><th className="text-right">Net Worth</th><th className="text-right">P&amp;L</th></tr></thead>
          <tbody>
            {(data?.rankings || []).map((r: any) => (
              <tr key={r.player_id} className={r.rank === 1 ? "bg-amber-50 font-medium" : ""}>
                <td className="font-bold">{r.rank}</td><td>{r.public_user_id}</td><td>{r.name}{r.status !== "ACTIVE" && <span className="text-xs text-red-600"> ({r.status})</span>}</td>
                <td className="text-right">{inr(r.available_cash)}</td><td className="text-right font-semibold">{inr(r.net_worth)}</td>
                <td className={`text-right ${Number(r.pnl) > 0 ? "text-emerald-600" : Number(r.pnl) < 0 ? "text-red-600" : ""}`}>{inr(r.pnl)}</td>
              </tr>
            ))}
            {(!data?.rankings || data.rankings.length === 0) && <tr><td colSpan={6} className="text-slate-400">No rankings yet — initialize a heat.</td></tr>}
          </tbody>
        </table>
      </div>
      <p className="px-4 py-2 text-xs text-slate-400 border-t border-slate-100">Ranked by net worth; ties go to whoever reached that net worth first.</p>
    </section>
  );
}

function Transactions({ tick }: { tick: number }) {
  const [items, setItems] = useState<any[]>([]); const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [f, setF] = useState({ tx: "", buyer: "", seller: "", dmat: "", stock: "", status: "", heat: "", from: "", to: "" });
  const [stocks, setStocks] = useState<any[]>([]); const [heats, setHeats] = useState<any[]>([]);
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF((x) => ({ ...x, [k]: e.target.value }));

  useEffect(() => {
    const p = new URLSearchParams({ page: String(page), limit: "25" });
    if (f.tx) p.set("public_transaction_id", f.tx);
    if (f.buyer) p.set("buyer_id", f.buyer); if (f.seller) p.set("seller_id", f.seller); if (f.dmat) p.set("dmat_id", f.dmat);
    if (f.stock) p.set("stock_id", f.stock); if (f.status) p.set("status", f.status); if (f.heat) p.set("heat_id", f.heat);
    if (f.from) p.set("date_from", new Date(f.from).toISOString()); if (f.to) p.set("date_to", new Date(f.to).toISOString());
    api(`/api/admin/transactions?${p}`).then((r) => { setItems(r.items); setTotal(r.total); }).catch(() => {});
  }, [tick, page, f]); // eslint-disable-line

  useEffect(() => { api("/api/admin/stocks").then(setStocks).catch(() => {}); api("/api/admin/heats").then(setHeats).catch(() => {}); }, []);

  return (
    <section className="card overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100 space-y-2">
        <h2 className="font-semibold">Transaction History ({total})</h2>
        <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-8 gap-2">
          <input className="input" placeholder="Tx ID (TX000001)" value={f.tx} onChange={set("tx")} />
          <input className="input" placeholder="Buyer ID" value={f.buyer} onChange={set("buyer")} />
          <input className="input" placeholder="Seller ID" value={f.seller} onChange={set("seller")} />
          <input className="input" placeholder="DMAT ID" value={f.dmat} onChange={set("dmat")} />
          <select className="input" value={f.stock} onChange={set("stock")}><option value="">All stocks</option>
            {stocks.map((s: any) => <option key={s.id} value={s.id}>{s.symbol}</option>)}</select>
          <select className="input" value={f.status} onChange={set("status")}>
            {TX_STATUSES.map((s) => <option key={s || "all"} value={s}>{s || "All statuses"}</option>)}</select>
          <select className="input" value={f.heat} onChange={set("heat")}><option value="">All heats</option>
            {heats.map((h: any) => <option key={h.id} value={h.id}>Heat {h.heat_number}</option>)}</select>
          <input className="input" type="datetime-local" value={f.from} onChange={set("from")} aria-label="From" />
          <input className="input" type="datetime-local" value={f.to} onChange={set("to")} aria-label="To" />
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[1100px]">
          <thead><tr><th>Tx ID</th><th>Buyer</th><th>Seller</th><th>DMAT</th><th>Stock</th><th className="text-right">Qty</th><th className="text-right">Exec Price</th><th className="text-right">Total</th><th className="text-right">Prev → New LTP</th><th>Status</th><th>Created</th><th>Buyer ✓</th><th>Seller ✓</th><th>Executed</th></tr></thead>
          <tbody>
            {items.map((t: any) => (
              <tr key={t.id}>
                <td className="font-medium whitespace-nowrap">{t.public_transaction_id}</td>
                <td className="whitespace-nowrap">{t.buyer?.public_user_id}<br /><span className="text-xs text-slate-400">{t.buyer?.name}</span></td>
                <td className="whitespace-nowrap">{t.seller?.public_user_id}<br /><span className="text-xs text-slate-400">{t.seller?.name}</span></td>
                <td>{t.dmat?.public_user_id}</td><td>{t.stock?.symbol}</td>
                <td className="text-right">{t.quantity}</td><td className="text-right">{inr(t.execution_price)}</td>
                <td className="text-right font-medium">{inr(t.total_amount)}</td>
                <td className="text-right whitespace-nowrap">{t.previous_ltp ? `${inr(t.previous_ltp)} → ${inr(t.updated_ltp)}` : "—"}</td>
                <td><span className="inline-block rounded-full px-2 py-0.5 text-[11px] font-semibold bg-slate-100">{t.status.replace(/_/g, " ")}</span></td>
                <td className="text-xs whitespace-nowrap">{fmtTime(t.created_at)}</td>
                <td className="text-xs whitespace-nowrap">{fmtTime(t.buyer_confirmed_at)}</td>
                <td className="text-xs whitespace-nowrap">{fmtTime(t.seller_confirmed_at)}</td>
                <td className="text-xs whitespace-nowrap">{fmtTime(t.executed_at)}</td>
              </tr>
            ))}
            {items.length === 0 && <tr><td colSpan={14} className="text-slate-400">No transactions match.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="px-4 py-2 flex gap-2 items-center text-sm text-slate-500 border-t border-slate-100">
        <button className="btn btn-ghost btn-sm" disabled={page <= 1} onClick={() => setPage((x) => x - 1)}>Prev</button>
        <span>Page {page}</span>
        <button className="btn btn-ghost btn-sm" disabled={page * 25 >= total} onClick={() => setPage((x) => x + 1)}>Next</button>
      </div>
    </section>
  );
}

function Audit({ tick }: { tick: number }) {
  const [items, setItems] = useState<any[]>([]); const [total, setTotal] = useState(0); const [page, setPage] = useState(1);
  const [action, setAction] = useState("");
  useEffect(() => {
    const p = new URLSearchParams({ page: String(page), limit: "25" });
    if (action) p.set("action_type", action);
    api(`/api/admin/audit-logs?${p}`).then((r) => { setItems(r.items); setTotal(r.total); }).catch(() => {});
  }, [tick, page, action]);
  const val = (v: any) => v == null ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v);
  return (
    <section className="card overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100 flex flex-wrap gap-2 items-center justify-between">
        <h2 className="font-semibold">Administrative Audit Log ({total})</h2>
        <input className="input !w-56" placeholder="Filter action e.g. CASH_ADJUSTED" value={action} onChange={(e) => { setAction(e.target.value); setPage(1); }} />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[900px]">
          <thead><tr><th>When</th><th>Admin</th><th>Action</th><th>Entity</th><th>Previous</th><th>New</th><th>Reason</th><th>Heat</th></tr></thead>
          <tbody>
            {items.map((a: any) => (
              <tr key={a.id}>
                <td className="text-xs whitespace-nowrap">{fmtTime(a.created_at)}</td><td className="text-xs">{a.admin_email}</td>
                <td className="font-medium whitespace-nowrap">{a.action_type}</td>
                <td className="whitespace-nowrap">{a.entity_type}: {a.entity_id}</td>
                <td className="text-xs max-w-[220px] break-words">{val(a.previous_value)}</td>
                <td className="text-xs max-w-[220px] break-words">{val(a.new_value)}</td>
                <td className="text-xs">{a.reason || "—"}</td><td>{a.heat_id ?? "—"}</td>
              </tr>
            ))}
            {items.length === 0 && <tr><td colSpan={8} className="text-slate-400">No audit records yet.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="px-4 py-2 flex gap-2 items-center text-sm text-slate-500 border-t border-slate-100">
        <button className="btn btn-ghost btn-sm" disabled={page <= 1} onClick={() => setPage((x) => x - 1)}>Prev</button>
        <span>Page {page}</span>
        <button className="btn btn-ghost btn-sm" disabled={page * 25 >= total} onClick={() => setPage((x) => x + 1)}>Next</button>
      </div>
    </section>
  );
}
