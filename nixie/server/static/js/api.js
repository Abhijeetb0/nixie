// tiny fetch helper + toasts + token handling
// If the dashboard was opened with ?token=... (remote access), remember it
// and attach it to every request + the WebSocket.

// safeStorage — localStorage can be ENTIRELY ABSENT (WebKit2GTK private mode,
// restricted browsers). If any module touches it directly at import time the
// whole dashboard dies with ReferenceError before rendering. Every read/write
// goes through here; when localStorage is missing we degrade to memory.
const memStore = new Map();

 export const safeStorage = {
  get(key) {
    try { return localStorage.getItem(key); } catch (_) { return memStore.has(key) ? memStore.get(key) : null; }
  },
  set(key, value) {
    try { localStorage.setItem(key, value); } catch (_) { memStore.set(key, value); }
  },
};

const urlToken = new URLSearchParams(location.search).get("token");
if (urlToken) safeStorage.set("nixie-token", urlToken);

export function authToken() {
  return safeStorage.get("nixie-token") || "";
}

export async function api(path, opts = {}) {
  const headers = new Headers(opts.headers || {});
  const tok = authToken();
  if (tok && !path.startsWith("/api/tts/file/")) headers.set("X-Nixie-Token", tok);
  const sep = path.includes("?") ? "&" : "?";
  const res = await fetch(tok && !path.startsWith("/api/tts/file/") ? `${path}${sep}token=${encodeURIComponent(tok)}` : path, {
    ...opts,
    headers,
  });
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("json") ? await res.json() : await res.text();
  if (!res.ok) {
    const msg = typeof data === "object" && data ? (data.detail || data.error || JSON.stringify(data)) : `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

export function toast(msg, type = "ok", ms = 3800) {
  const root = document.getElementById("toasts");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  root.appendChild(el);
  setTimeout(() => el.remove(), ms);
}

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}
