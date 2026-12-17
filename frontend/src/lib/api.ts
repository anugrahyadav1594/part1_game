"use client";
import { useEffect, useRef } from "react";

export class ApiError extends Error {
  code: string;
  status: number;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Requested-With": "XMLHttpRequest",
      ...(options.headers || {}),
    },
    ...options,
  });
  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data?.detail;
    if (detail && typeof detail === "object") throw new ApiError(res.status, detail.code || "ERROR", detail.message || "Request failed");
    throw new ApiError(res.status, "ERROR", typeof detail === "string" ? detail : `Request failed (${res.status})`);
  }
  return data as T;
}

export const inr = (v: any): string => {
  const n = Number(v ?? 0);
  if (!Number.isFinite(n)) return "₹0.00";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(n);
};

export const fmtNum = (v: any): string => {
  const n = Number(v ?? 0);
  return new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(n);
};

export const fmtTime = (iso: string | null | undefined): string => {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("en-IN", { hour12: false });
};

export function wsUrl(): string {
  const pub = process.env.NEXT_PUBLIC_WS_URL;
  if (pub) return pub;
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/ws`;
}

/** Live updates over WebSocket. On (re)connect the callback fires so the page
 *  refetches authoritative REST state (we never assume every message arrived). */
export function useLiveUpdates(onEvent: () => void, enabled = true) {
  const cb = useRef(onEvent);
  cb.current = onEvent;
  useEffect(() => {
    if (!enabled) return;
    let ws: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let closed = false;
    const connect = () => {
      try {
        ws = new WebSocket(wsUrl());
      } catch {
        retry = setTimeout(connect, 3000);
        return;
      }
      ws.onopen = () => cb.current();
      ws.onmessage = () => cb.current();
      ws.onerror = () => { try { ws?.close(); } catch {} };
      ws.onclose = () => {
        if (!closed) retry = setTimeout(connect, 3000);
      };
    };
    connect();
    return () => {
      closed = true;
      if (retry) clearTimeout(retry);
      try { ws?.close(); } catch {}
    };
  }, [enabled]);
}

export async function logoutToLogin() {
  try { await api("/api/auth/logout", { method: "POST", body: "{}" }); } catch {}
  window.location.href = "/";
}
