// WebSocket client with auto-reconnect
const handlers = new Map();
let ws = null;

export function on(type, fn) {
  if (!handlers.has(type)) handlers.set(type, []);
  handlers.get(type).push(fn);
}

function dispatch(event) {
  (handlers.get(event.type) || []).forEach((fn) => {
    try { fn(event); } catch (e) { console.warn("ws handler error", e); }
  });
  (handlers.get("*") || []).forEach((fn) => fn(event));
}

export function connect(statusCb) {
  const open = () => {
    ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onopen = () => statusCb(true);
    ws.onmessage = (m) => {
      try { dispatch(JSON.parse(m.data)); } catch (_) { /* ignore */ }
    };
    ws.onclose = () => { statusCb(false); setTimeout(open, 2500); };
    ws.onerror = () => { try { ws.close(); } catch (_) {} };
  };
  open();
  setInterval(() => { if (ws && ws.readyState === 1) ws.send("ping"); }, 20000);
}
