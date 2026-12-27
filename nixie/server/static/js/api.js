// tiny fetch helper + toasts + token handling
// If the dashboard was opened with ?token=... (remote access), remember it
// and attach it to every request + the WebSocket.
const urlToken = new URLSearchParams(location.search).get("token");
if (urlToken) localStorage.setItem("nixie-token", urlToken);

export function authToken() {
  return localStorage.getItem("nixie-token") || "";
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
