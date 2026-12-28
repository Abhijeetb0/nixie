// Panels: agents, memory, requests, providers, tools, settings, integrations
import { api, toast, esc, safeStorage } from "./api.js";
import { t } from "./i18n.js";

const VOICES = [
  ["en-IN-NeerjaNeural", "Neerja — IN female"],
  ["en-IN-AaravNeural", "Aarav — IN male"],
  ["en-IN-HeeraNeural", "Heera — IN female"],
  ["en-IN-RehaanNeural", "Rehaan — IN male"],
  ["en-US-JennyNeural", "Jenny — US female"],
  ["en-US-GuyNeural", "Guy — US male"],
  ["en-GB-SoniaNeural", "Sonia — UK female"],
];

// ══ AGENTS ══
export function renderAgents(agents, allTools, providers, callbacks) {
  const grid = document.getElementById("agents-grid");
  grid.innerHTML = "";
  document.getElementById("btn-new-agent").onclick = () => newAgentModal(allTools, providers, callbacks.reload);

  agents.forEach((a) => {
    const card = document.createElement("div");
    card.className = "card agent-card";
    card.dataset.key = a.key;
    const binding = a.model || "- / -";
    const [prov, model] = binding.includes("/") ? binding.split(" / ") : [binding, ""];

    const provOptions = providers
      .map((p) => `<option value="${esc(p.name)}" ${p.name === prov.trim() ? "selected" : ""}>${esc(p.label)}</option>`)
      .join("");

    card.innerHTML = `
      <div class="ac-head">
        <div class="ac-emoji">${esc(a.emoji || "🤖")}</div>
        <div class="ac-title">
          <h3>${esc(a.name)} ${a.custom ? '<span class="hint">' + t("agents.custom") + "</span>" : ""}</h3>
          <p>${esc(a.role || "")}</p>
        </div>
        <label class="switch" title="on/off"><input type="checkbox" class="switch agent-toggle" ${a.enabled ? "checked" : ""}></label>
      </div>
      <div class="ac-stats">
        <span class="chip">📋 ${a.tasks} ${t("agents.tasks")}</span>
        <span class="chip">🧰 ${a.tool_count} tools</span>
      </div>
      <div class="ac-controls">
        <select class="agent-prov">${provOptions}</select>
        <input class="agent-model search-input mono" style="flex:1;min-width:110px" value="${esc((model || "").trim())}" placeholder="model id" />
        <button class="pill-btn save-bind">💾</button>
      </div>
      <div class="tools-line">${a.tools.slice(0, 12).map((x) => `<span class="t-chip">${esc(x)}</span>`).join("")}${a.tools.length > 12 ? `<span class="t-chip">+${a.tools.length - 12}</span>` : ""}</div>
      <div class="ac-actions" style="display:flex;gap:8px;margin-top:auto">
        <button class="pill-btn chat-btn">💬 ${t("agents.chat")}</button>
        <button class="pill-btn details-btn">▾ ${t("agents.details")}</button>
        ${a.custom ? '<button class="pill-btn del-agent" style="border-color:var(--red);color:var(--red)">🗑</button>' : ""}
      </div>`;

    // toggle
    card.querySelector(".agent-toggle").addEventListener("change", async (e) => {
      await api(`/api/agents/${a.key}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: e.target.checked }),
      });
      toast(`${a.emoji} ${a.name} ${e.target.checked ? "on" : "off"}`);
      callbacks.reload();
    });

    // binding save
    card.querySelector(".save-bind").addEventListener("click", async () => {
      const p = card.querySelector(".agent-prov").value;
      const m = card.querySelector(".agent-model").value.trim();
      if (!m) return toast("Model ID likho", "err");
      await api(`/api/agents/${a.key}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ binding: { provider: p, model: m } }),
      });
      toast("💾 Model updated");
      callbacks.reload();
    });

    // chat with this agent
    card.querySelector(".chat-btn").addEventListener("click", () => callbacks.chatWith(a.key));

    // details drawer — shows the REAL system prompt from the API
    const det = card.querySelector(".details-btn");
    det.addEventListener("click", () => {
      let body = card.querySelector(".ac-detail");
      if (body) { body.remove(); det.textContent = "▾ " + t("agents.details"); return; }
      det.textContent = "▴ " + t("agents.details");
      body = document.createElement("div");
      body.className = "ac-detail";
      body.innerHTML = `
        <label class="muted" style="font-size:11px">SYSTEM PROMPT</label>
        <textarea class="ac-prompt" rows="7" ${a.custom ? "" : "disabled"}>${esc(a.system_prompt || "")}</textarea>
        ${a.custom
          ? '<button class="pill-btn save-prompt">💾 ' + t("agents.save") + "</button>"
          : "<p class='muted small'>Built-in agents ke prompt code me hain — custom agent banao toh edit kar sakte ho.</p>"}`;
      card.appendChild(body);
      body.querySelector(".save-prompt")?.addEventListener("click", async () => {
        const val = body.querySelector("textarea").value;
        try {
          await api(`/api/agents/${a.key}`, {
            method: "PATCH", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ system_prompt: val }),
          });
          // keep this card's data in sync — otherwise re-opening the drawer
          // re-renders the STALE pre-edit prompt and the save looks undone
          a.system_prompt = val;
          toast("💾 saved");
        } catch (e) { toast(e.message, "err"); }
      });
    });

    // delete custom
    card.querySelector(".del-agent")?.addEventListener("click", async () => {
      if (!confirm(`Delete custom agent "${a.name}"?`)) return;
      await api(`/api/agents/${a.key}`, { method: "DELETE" });
      toast("deleted");
      callbacks.reload();
    });

    grid.appendChild(card);
  });
}

function newAgentModal(allTools, providers, reload) {
  const root = document.getElementById("modal-root");
  root.innerHTML = `
    <div class="modal-back">
      <div class="modal">
        <h3>🤖 ${t("agents.new")}</h3>
        <label>Name</label><input id="na-name" placeholder="PDF Wizard" />
        <label>Emoji</label><input id="na-emoji" value="🤖" maxlength="4" />
        <label>Role (ek line me)</label><input id="na-role" placeholder="PDF files process karta hai" />
        <label>System prompt</label>
        <textarea id="na-prompt" placeholder="You are a specialist who…"></textarea>
        <label>Model (provider + model id)</label>
        <div style="display:flex;gap:8px">
          <select id="na-prov" style="flex:1">${providers.map((p) => `<option value="${esc(p.name)}">${esc(p.label)}</option>`).join("")}</select>
          <input id="na-model" class="mono" style="flex:1" placeholder="qwen/qwen3.8-27b" />
        </div>
        <label>Tools</label>
        <div class="checks">${allTools.filter((x) => x !== "delegate").map((x) => `<label><input type="checkbox" value="${esc(x)}"> ${esc(x)}</label>`).join("")}</div>
        <div class="m-actions">
          <button class="pill-btn" id="na-cancel">${t("agents.cancel")}</button>
          <button class="grad-btn" id="na-save">${t("agents.save")}</button>
        </div>
      </div>
    </div>`;
  const close = () => (root.innerHTML = "");
  root.querySelector("#na-cancel").onclick = close;
  root.querySelector("#na-save").onclick = async () => {
    const name = root.querySelector("#na-name").value.trim();
    if (!name) return toast("naam likho", "err");
    const tools = [...root.querySelectorAll(".checks input:checked")].map((c) => c.value);
    try {
      await api("/api/agents", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name, emoji: root.querySelector("#na-emoji").value || "🤖",
          role: root.querySelector("#na-role").value,
          system_prompt: root.querySelector("#na-prompt").value || `You are ${name}, a helpful specialist.`,
          tools, provider: root.querySelector("#na-prov").value,
          model: root.querySelector("#na-model").value.trim(),
        }),
      });
      toast("🤖 Agent ready!");
      close();
      reload();
    } catch (e) { toast(e.message, "err"); }
  };
}

// ══ REQUESTS ══
let reqFilter = "";

export async function renderRequests(agentFilter = reqFilter) {
  reqFilter = agentFilter;
  const wrap = document.getElementById("req-list");
  const filtersEl = document.getElementById("req-filters");
  if (!wrap) return;
  let tasks = [];
  try {
    tasks = (await api(`/api/tasks?limit=100${agentFilter ? `&agent=${encodeURIComponent(agentFilter)}` : ""}`)).tasks;
  } catch (e) {
    wrap.innerHTML = `<p class="muted">⚠️ ${esc(e.message)}</p>`;
    return;
  }

  // agent filter chips
  const agentKeys = [...new Set(tasks.map((x) => x.agent))];
  filtersEl.innerHTML =
    `<button class="qchip ${!agentFilter ? "active" : ""}" data-f="">${t("req.all")}</button>` +
    agentKeys.map((k) => `<button class="qchip ${k === agentFilter ? "active" : ""}" data-f="${esc(k)}">${esc(k)}</button>`).join("");
  filtersEl.querySelectorAll("button").forEach((b) => {
    b.onclick = () => renderRequests(b.dataset.f);
  });

  wrap.innerHTML = tasks.length ? "" : `<p class="muted">— abhi tak koi request nahi —</p>`;
  tasks.forEach((task) => {
    const item = document.createElement("div");
    item.className = "req-item";
    item.dataset.id = task.id;
    const status = task.status === "done" ? "✅" : task.status === "running" ? "⏳" : "⚠️";
    const time = (task.ts || "").replace("T", " ").slice(0, 16);
    item.innerHTML = `
      <div class="req-row">
        <span class="req-status">${status}</span>
        <div class="req-main">
          <div class="req-title">${esc(task.title || "(untitled)")}</div>
          <div class="req-meta">
            <span class="t-chip">${esc(task.agent)}</span>
            <span class="muted small">#${task.id}</span>
            <span class="muted small">${esc(time)}</span>
            <span class="muted small">${esc(task.status)}</span>
          </div>
        </div>
        <button class="pill-btn req-open-btn">${t("req.open")} ▾</button>
      </div>
      <div class="req-detail" hidden></div>`;
    item.querySelector(".req-open-btn").addEventListener("click", async () => {
      const detail = item.querySelector(".req-detail");
      if (!detail.hidden) { detail.hidden = true; return; }
      detail.hidden = false;
      if (detail.dataset.loaded) return;
      detail.innerHTML = `<p class="muted">…</p>`;
      try {
        const full = await api(`/api/task/${task.id}`);
        detail.dataset.loaded = "1";
        const tools = (full.tool_calls || [])
          .map((tc) => `<span class="t-chip ${tc.ok === 1 || tc.ok === true ? "" : "bad"}">${tc.ok === 1 || tc.ok === true ? "🔧" : "❌"} ${esc(tc.tool)}${tc.agent ? " · " + esc(tc.agent) : ""}</span>`)
          .join(" ") || '<span class="muted small">no tools</span>';
        detail.innerHTML = `
          <div class="req-tools">${tools}</div>
          <div class="req-reply">${esc((full.reply || "").slice(0, 2500))}</div>`;
      } catch (e) {
        detail.innerHTML = `<p class="muted">⚠️ ${esc(e.message)}</p>`;
      }
    });
    wrap.appendChild(item);
  });
}

// ══ MEMORY ══
export function renderMemory(memories, stats) {
  const chips = document.getElementById("mem-chips");
  chips.innerHTML = `<div class="chip"><span>total</span><b>${stats.total || 0}</b></div>` +
    Object.entries(stats).filter(([k]) => k !== "total").map(
      ([k, v]) => `<div class="chip"><span>${esc(k)}</span><b>${v}</b></div>`
    ).join("");

  const list = document.getElementById("mem-list");
  list.innerHTML = memories.length ? "" : `<li class="muted" style="border:none">— empty —</li>`;
  memories.forEach((m) => {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="kind-badge kind-${esc(m.kind)}">${esc(m.kind)}</span>
      <span class="val">${esc(m.value)}${m.key ? ` <span class="muted small">· ${esc(m.key)}</span>` : ""}</span>
      <span class="imp">★${Number(m.importance).toFixed(1)}</span>
      <button title="delete">✕</button>`;
    li.querySelector("button").onclick = async () => {
      await api(`/api/memory/${m.id}`, { method: "DELETE" });
      li.remove();
      refreshMemoryStats(); // counters must stay in sync
    };
    list.appendChild(li);
  });

  const search = document.getElementById("mem-search");
  search.oninput = debounce(async () => {
    const res = await api(`/api/memory?q=${encodeURIComponent(search.value)}`);
    renderMemory(res.memories, (await api("/api/overview")).memory); // fresh stats, not stale
  }, 300);

  const addBtn = document.getElementById("mem-add-btn");
  addBtn.onclick = async () => {
    const value = document.getElementById("mem-value").value.trim();
    if (!value) return;
    try {
      await api("/api/memory", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: document.getElementById("mem-kind").value, value, importance: 3 }),
      });
      document.getElementById("mem-value").value = "";
      toast("🧠 saved");
      window.__nixieReload?.();
    } catch (e) { toast(e.message, "err"); }
  };
}

function refreshMemoryStats() {
  api("/api/overview").then((o) => {
    const chips = document.getElementById("mem-chips");
    if (!chips) return;
    const stats = o.memory || {};
    chips.innerHTML = `<div class="chip"><span>total</span><b>${stats.total || 0}</b></div>` +
      Object.entries(stats).filter(([k]) => k !== "total").map(
        ([k, v]) => `<div class="chip"><span>${esc(k)}</span><b>${v}</b></div>`
      ).join("");
    const statMem = document.getElementById("stat-mem");
    if (statMem) statMem.textContent = stats.total || 0;
  }).catch(() => {});
}

export function renderSession() {
  const list = document.getElementById("session-list");
  if (!list) return;
  api("/api/session").then((res) => {
    const turns = res.turns || [];
    if (!turns.length) {
      list.innerHTML = `<li class="muted">${t("memory.sessionEmpty")}</li>`;
      return;
    }
    list.innerHTML = "";
    turns.slice().reverse().forEach((x) => {
      const li = document.createElement("li");
      li.innerHTML = `<b>${x.role === "user" ? "🙋 You" : "🧚 Nixie"}</b><div>${esc(x.text)}</div>`;
      list.appendChild(li);
    });
  }).catch(() => {
    list.innerHTML = "<li>—</li>";
  });
}

export function renderFeedback(items) {
  const list = document.getElementById("feedback-list");
  if (!list) return;
  list.innerHTML = items.length ? "" : "<li>—</li>";
  items.forEach((f) => {
    const li = document.createElement("li");
    li.textContent = `${f.rating >= 4 ? "👍" : "👎"} task #${f.task_id} — ${f.comment || "(no comment)"}`;
    list.appendChild(li);
  });
}

// ══ PROVIDERS ══
export function renderProviders(providers, reload) {
  const grid = document.getElementById("providers-grid");
  grid.innerHTML = "";
  document.getElementById("btn-new-provider").onclick = () => newProviderModal(reload);

  providers.forEach((p) => {
    const card = document.createElement("div");
    card.className = "card provider-card";
    const caps = (p.capabilities || []).map(
      (c) => `<span class="cap-chip${c === "fast" || c === "free" || c === "large_context" ? " on" : ""}">${esc(c)}</span>`
    ).join("");
    const cached = p.models_cached ? `<span class="muted small">⇩ ${p.models_cached} cached${p.models_cached_at ? " · " + esc(p.models_cached_at) : ""}</span>` : '<span class="muted small">no live cache</span>';
    card.innerHTML = `
      <div class="pc-head">
        <h3>${esc(p.label)}</h3>
        <span class="key-badge ${p.has_key ? "key-ok" : "key-miss"}">${p.has_key ? "KEY ✓" : "NO KEY"}</span>
      </div>
      <div class="pc-url">${esc(p.base_url)}</div>
      <div class="pc-key">🔑 ${esc(p.key_preview || "—")}</div>
      <div class="pc-caps">${caps}</div>
      <div class="pc-models">${p.models.slice(0, 8).map((m) => `<span class="t-chip">${esc(m)}</span>`).join("") || '<span class="muted small">no models listed</span>'}</div>
      <div class="pc-cache">${cached}</div>
      <div class="pc-actions">
        <button class="pill-btn test">⚡ ${t("prov.test")}</button>
        <button class="pill-btn fetch">⇩ ${t("prov.fetch")}</button>
        ${p.custom ? '<button class="pill-btn rm" style="border-color:var(--red);color:var(--red)">🗑</button>' : ""}
      </div>`;
    card.querySelector(".test").onclick = async (e) => {
      const btn = e.target.closest("button");
      btn.textContent = "…";
      try {
        const res = await api(`/api/providers/${encodeURIComponent(p.name)}/test`, { method: "POST" });
        toast(res.ok ? `✅ ${p.label}: ${res.detail} (${res.latency_ms}ms)` : `❌ ${p.label}: ${res.detail}`, res.ok ? "ok" : "err", 5200);
      } catch (err) { toast(err.message, "err"); }
      btn.innerHTML = `⚡ ${t("prov.test")}`;
    };
    card.querySelector(".fetch").onclick = async (e) => {
      const btn = e.target.closest("button");
      btn.textContent = "…";
      try {
        // refresh=1 → live fetch + persisted to ~/.nixie/cache/models.json
        const res = await api(`/api/providers/${encodeURIComponent(p.name)}/models?refresh=1`);
        if (res.models.length) {
          toast(`⇩ ${res.models.length} models cached${res.cached_at ? " · " + res.cached_at : ""}`, "ok", 6000);
          reload();
        } else toast("no models / key missing", "err");
      } catch (err) { toast(err.message, "err"); }
      btn.innerHTML = `⇩ ${t("prov.fetch")}`;
    };
    card.querySelector(".rm")?.addEventListener("click", async () => {
      if (!confirm(`Remove provider "${p.label}"?`)) return;
      await api(`/api/providers/${encodeURIComponent(p.name)}`, { method: "DELETE" });
      reload();
    });
    grid.appendChild(card);
  });
}

function newProviderModal(reload) {
  const root = document.getElementById("modal-root");
  root.innerHTML = `
    <div class="modal-back">
      <div class="modal">
        <h3>🔌 ${t("prov.add")}</h3>
        <label>Name (lowercase, no spaces)</label><input id="np-name" placeholder="myapi" />
        <label>Label</label><input id="np-label" placeholder="My API" />
        <label>Base URL (OpenAI-compatible)</label>
        <input id="np-url" class="mono" placeholder="https://api.example.com/v1" />
        <label>API key</label><input id="np-key" type="password" placeholder="sk-… (ya env:MY_API_KEY)" />
        <label>Models (comma / newline separated)</label>
        <textarea id="np-models" placeholder="model-a&#10;model-b"></textarea>
        <p class="muted small" style="margin-top:8px">🔑 Key sirf tumhare laptop pe (~/.nixie/providers.json) save hota hai — kahin upload nahi hota.</p>
        <div class="m-actions">
          <button class="pill-btn" id="np-cancel">${t("agents.cancel")}</button>
          <button class="grad-btn" id="np-save">${t("agents.save")}</button>
        </div>
      </div>
    </div>`;
  const close = () => (root.innerHTML = "");
  root.querySelector("#np-cancel").onclick = close;
  root.querySelector("#np-save").onclick = async () => {
    try {
      await api("/api/providers", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: root.querySelector("#np-name").value,
          label: root.querySelector("#np-label").value,
          base_url: root.querySelector("#np-url").value,
          api_key: root.querySelector("#np-key").value,
          models: root.querySelector("#np-models").value,
        }),
      });
      toast("🔌 Provider added!");
      close();
      reload();
    } catch (e) { toast(e.message, "err"); }
  };
}

// ══ TOOLS ══
export function renderToolStatus(tools) {
  const el = document.getElementById("tool-status");
  el.innerHTML = "";
  tools.forEach((tool) => {
    const chip = document.createElement("div");
    chip.className = "chip";
    chip.innerHTML = `<span class="dot ${tool.ok ? "on" : tool.name === "llm" ? "err" : "warn"}"></span>
      <span>${esc(tool.label)}</span><span class="muted small">${esc(tool.detail || "")}</span>`;
    el.appendChild(chip);
  });
}

export function initToolsPanel() {
  // screen
  document.getElementById("screen-capture").onclick = async () => {
    try {
      const res = await api("/api/screen");
      const img = document.getElementById("screen-img");
      img.src = `data:image/jpeg;base64,${res.image}`;
      img.hidden = false;
    } catch (e) { toast(e.message, "err", 5200); }
  };
  document.getElementById("screen-ask-btn").onclick = async () => {
    const q = document.getElementById("screen-question").value.trim();
    if (!q) return;
    const ans = document.getElementById("screen-answer");
    ans.hidden = false;
    ans.textContent = "👀 screen dekh rahi hun…";
    try {
      const res = await api("/api/screen/ask", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q }),
      });
      if (res.image) {
        const img = document.getElementById("screen-img");
        img.src = `data:image/jpeg;base64,${res.image}`;
        img.hidden = false;
      }
      ans.textContent = res.answer || res.error || "…";
    } catch (e) { ans.textContent = "⚠️ " + e.message; }
  };

  // media lab
  const fileInput = document.getElementById("ml-file");
  let mode = "audio";
  document.getElementById("ml-audio").onclick = () => { mode = "audio"; fileInput.accept = "audio/*"; fileInput.click(); };
  document.getElementById("ml-video").onclick = () => { mode = "video"; fileInput.accept = "video/*"; fileInput.click(); };
  document.getElementById("ml-image").onclick = () => { mode = "image"; fileInput.accept = "image/*"; fileInput.click(); };
  fileInput.onchange = async () => {
    const f = fileInput.files[0];
    if (!f) return;
    const out = document.getElementById("media-result");
    out.hidden = false;
    out.textContent = "⏳ process ho raha hai…";
    const fd = new FormData();
    fd.append("file", f);
    fd.append("question", "");
    try {
      const res = await api("/api/media/analyze", { method: "POST", body: fd });
      if (res.kind === "audio") out.textContent = `🎙 Transcript:\n\n${res.transcript}`;
      else if (res.kind === "video") out.textContent = `🎬 (${Math.round(res.duration)}s, ${res.frames_used} frames)\n\n${res.answer}${res.transcript ? `\n\n— Transcript:\n${res.transcript}` : ""}`;
      else out.textContent = `🖼 ${res.answer}`;
    } catch (e) { out.textContent = "⚠️ " + e.message; }
    fileInput.value = "";
  };

  // files
  const fsPath = document.getElementById("fs-path");
  fsPath.value = "~";
  fsPath.onchange = loadFiles;
  document.getElementById("fs-list").onclick = async (e) => {
    const item = e.target.closest(".fs-item");
    if (!item) return;
    if (item.dataset.type === "dir") {
      fsPath.value = item.dataset.path;
      loadFiles();
    } else {
      try {
        const res = await api(`/api/fs/read?path=${encodeURIComponent(item.dataset.path)}`);
        if (res.ok) {
          const out = document.getElementById("media-result");
          out.hidden = false;
          out.textContent = `📄 ${item.dataset.path}\n\n${String(res.content).slice(0, 4000)}`;
          document.querySelector("#tab-tools").scrollIntoView();
        }
      } catch (err) {
        toast(err.message, "err");
      }
    }
  };
  function loadFiles() {
    const list = document.getElementById("fs-list");
    list.innerHTML = "<li class='muted'>…</li>";
    api(`/api/fs/list?path=${encodeURIComponent(fsPath.value)}`).then((res) => {
      list.innerHTML = "";
      if (res.parent !== undefined) {
        const up = document.createElement("div");
        up.className = "fs-item";
        up.innerHTML = "📁 ..";
        up.onclick = () => { fsPath.value = res.parent || "~"; loadFiles(); };
        list.appendChild(up);
      }
      res.entries.forEach((e2) => {
        const item = document.createElement("div");
        item.className = "fs-item";
        item.dataset.type = e2.type;
        item.dataset.path = (res.path.replace(/\/$/, "")) + "/" + e2.name;
        item.innerHTML = `${e2.type === "dir" ? "📁" : "📄"} <span>${esc(e2.name)}</span><span class="sz">${fmtSize(e2.size)}</span>`;
        list.appendChild(item);
      });
    }).catch((e) => { list.innerHTML = `<li class="muted">⚠️ ${esc(e.message)}</li>`; });
  }
  loadFiles();
}

// ══ SETTINGS ══
// ══ MODEL ROUTING ══
// provider → [model ids] from template + ~/.nixie cache — powers the
// searchable dropdowns. Cached in-module so switching tabs is instant.
let _modelIndex = null;
async function fetchModelIndex() {
  if (_modelIndex) return _modelIndex;
  try {
    const r = await api("/api/models");
    _modelIndex = r.models || {};
  } catch (_) { _modelIndex = {}; }
  return _modelIndex;
}

const SPECIAL_BINDING_META = {
  vision_binding: { emoji: "👁", label: "vision (images/video)" },
  stt_binding: { emoji: "🎙", label: "speech-to-text" },
  reflection_binding: { emoji: "🪞", label: "self-reflection (learning)" },
};

function buildModelBindings(s, providers, agents) {
  const wrap = document.getElementById("model-bindings");
  wrap.innerHTML = '<div class="set-row"><span class="muted small">loading models…</span></div>';
  fetchModelIndex().then((index) => {
    wrap.innerHTML = "";
    // one searchable dropdown per provider (datalist = type-ahead model ids)
    wrap.innerHTML += Object.entries(index)
      .map(([prov, models]) =>
        `<datalist id="dl-${esc(prov)}">${models.map((m) => `<option value="${esc(m)}"></option>`).join("")}</datalist>`
      )
      .join("");

    const entries = [
      ...Object.entries(s.bindings || {}),
      ["vision_binding", s.vision_binding],
      ["stt_binding", s.stt_binding],
      ["reflection_binding", s.reflection_binding],
    ];

    const saveBinding = async (key, binding, isAgent) => {
      if (isAgent) {
        await api(`/api/agents/${encodeURIComponent(key)}`, {
          method: "PATCH", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ binding }),
        });
      } else {
        await api("/api/settings", {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ [key]: binding }),
        });
      }
      toast("💾 routing saved");
    };

    entries.forEach(([key, b]) => {
      if (!b) return;
      const agent = (agents || []).find((a) => a.key === key);
      const meta = SPECIAL_BINDING_META[key] || {};
      const isAgent = Boolean(agent) || !SPECIAL_BINDING_META[key];
      const row = document.createElement("div");
      row.className = "binding-row";
      row.innerHTML = `
        <div class="set-row" style="border-bottom:none;padding-bottom:2px">
          <label>${agent ? agent.emoji + " " + esc(agent.name) : (meta.emoji || "") + " " + esc(meta.label || key)}</label>
          <div class="binding-controls">
            <select class="mb-prov">${providers.map((p) => `<option value="${esc(p.name)}" ${p.name === b.provider ? "selected" : ""}>${esc(p.label)}</option>`).join("")}</select>
            <input class="mb-model search-input mono" style="width:190px" list="dl-${esc(b.provider || "")}" value="${esc(b.model)}" />
          </div>
        </div>
        <div class="set-row set-sub" style="border-bottom:none;padding-top:0">
          <label class="muted small">↪ fallbacks</label>
          <input class="mb-fb search-input mono" style="min-width:0;flex:1" value="${esc((b.fallbacks || []).join(", "))}"
                 placeholder="groq/openai/gpt-oss-120b, openai/gpt-4o-mini" />
        </div>`;

      const provSel = row.querySelector(".mb-prov");
      const modelInp = row.querySelector(".mb-model");
      const fbInp = row.querySelector(".mb-fb");
      provSel.addEventListener("change", () => {
        modelInp.setAttribute("list", `dl-${provSel.value}`);
      });

      const collect = () => {
        const binding = { provider: provSel.value, model: modelInp.value.trim() };
        const fbs = fbInp.value.split(",").map((x) => x.trim()).filter(Boolean);
        if (fbs.length) binding.fallbacks = fbs;
        return binding;
      };
      modelInp.addEventListener("change", () => saveBinding(key, collect(), isAgent));
      fbInp.addEventListener("change", () => saveBinding(key, collect(), isAgent));
      provSel.addEventListener("change", () => saveBinding(key, collect(), isAgent));
      wrap.appendChild(row);
    });
  });
}

export function renderSettings(settings, providers, agents, callbacks = {}) {
  const s = settings;
  const lang = document.getElementById("set-lang");
  lang.value = s.language || "en";
  lang.onchange = () => {
    import("./i18n.js").then((m) => {
      m.setLang(lang.value);
      api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ language: lang.value }) });
    });
  };

  document.getElementById("set-reflect").checked = s.auto_reflect !== false;
  document.getElementById("set-reflect").onchange = (e) =>
    api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ auto_reflect: e.target.checked }) });

  const shell = document.getElementById("set-shell");
  shell.value = s.shell_mode || "full_auto";
  shell.onchange = () =>
    api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ shell_mode: shell.value }) });

  // task routing — auto | planned | direct
  const routing = document.getElementById("set-routing");
  if (routing) {
    routing.value = s.routing_mode || "auto";
    routing.onchange = () =>
      api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ routing_mode: routing.value }) });
  }

  document.getElementById("set-headless").checked = s.browser_headless !== false;
  document.getElementById("set-headless").onchange = (e) =>
    api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ browser_headless: e.target.checked }) });

  document.getElementById("set-tts").checked = (s.tts || {}).enabled !== false;
  document.getElementById("set-tts").onchange = (e) => {
    api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tts: { enabled: e.target.checked } }) });
    callbacks.onTtsChange && callbacks.onTtsChange(e.target.checked);
  };

  // wake word preference
  const wakeChk = document.getElementById("set-wake");
  if (wakeChk) {
    wakeChk.checked = safeStorage.get("nixie-wake") === "on";
    wakeChk.onchange = () => {
      safeStorage.set("nixie-wake", wakeChk.checked ? "on" : "off");
      callbacks.onWakeChange && callbacks.onWakeChange(wakeChk.checked);
    };
  }

  const voiceSel = document.getElementById("set-voice");
  voiceSel.innerHTML = VOICES.map(([v, l]) => `<option value="${v}">${l}</option>`).join("");
  voiceSel.value = (s.tts || {}).voice || "en-IN-NeerjaNeural";
  voiceSel.onchange = () =>
    api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tts: { voice: voiceSel.value } }) });

  document.getElementById("voice-test").onclick = async () => {
    try {
      const res = await fetch("/api/tts", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: "Hello! Main Nixie bol rahi hun — voice test ho gaya!" }),
      });
      if (!res.ok) throw new Error("TTS failed");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.onended = () => URL.revokeObjectURL(url);
      audio.play().catch(() => {});
    } catch (e) { toast(e.message, "err"); }
  };

  // token budget per task (0 = unlimited)
  const mt = document.getElementById("set-max-tokens");
  if (mt) {
    mt.value = s.max_task_tokens ?? 150000;
    mt.onchange = () =>
      api("/api/settings", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ max_task_tokens: parseInt(mt.value || "0", 10) || 0 }),
      });
  }

  // Phase 7: performance presets — routing + budget + timeouts in one click
  const preset = document.getElementById("set-preset");
  if (preset) {
    const PRESETS = {
      fast:     { routing_mode: "direct",   max_task_tokens: 80000,  subtask_timeout_s: 30, task_timeout_s: 90 },
      balanced: { routing_mode: "auto",     max_task_tokens: 150000, subtask_timeout_s: 45, task_timeout_s: 120 },
      deep:     { routing_mode: "planned", max_task_tokens: 250000, subtask_timeout_s: 90, task_timeout_s: 300 },
    };
    const applyPreset = (name, save) => {
      const P = PRESETS[name];
      if (!P) return;
      if (save) {
        api("/api/settings", {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(P),
        })
          .then(() => toast(`⚡ Preset applied: ${name}`))
          .catch((e) => toast(e.message, "err"));
      }
      // reflect the preset in the visible controls immediately
      if (routing) routing.value = P.routing_mode;
      if (mt) mt.value = P.max_task_tokens;
    };
    // detect the current preset from saved settings
    preset.value = s.routing_mode === "direct" ? "fast" : s.routing_mode === "planned" ? "deep" : "balanced";
    preset.onchange = () => applyPreset(preset.value, true);
  }

  // model bindings — every agent + vision/stt/reflection, with searchable
  // model dropdowns and per-binding fallback chains
  buildModelBindings(s, providers, agents);

  document.getElementById("data-dir").textContent = "~/.nixie";
  document.getElementById("export-mem").onclick = async () => {
    const res = await api("/api/memory");
    const blob = new Blob([JSON.stringify(res.memories, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "nixie-memory.json";
    a.click();
  };

  renderIntegrations();
}

// ══ INTEGRATIONS ══
export function renderIntegrations() {
  const saveBtn = document.getElementById("tg-save");
  if (!saveBtn) return;

  saveBtn.onclick = async () => {
    const token = document.getElementById("tg-token").value.trim();
    if (!token) return toast("token paste karo", "err");
    saveBtn.textContent = "…";
    try {
      const res = await api("/api/integrations/telegram", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ bot_token: token }),
      });
      toast(`✅ Connected: @${res.bot.username}`);
      loadTgStatus();
    } catch (e) {
      toast(e.message, "err", 6000);
    }
    saveBtn.textContent = "Save token";
  };

  document.getElementById("notion-save").onclick = async () => {
    const token = document.getElementById("notion-token").value.trim();
    if (!token) return toast("token paste karo", "err");
    try {
      await api("/api/integrations/notion", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      document.getElementById("notion-token").value = "";
      toast("📓 Notion connected");
    } catch (e) { toast(e.message, "err"); }
  };

  loadTgStatus();
}

async function loadTgStatus() {
  const box = document.getElementById("tg-chats");
  if (!box) return;
  try {
    const st = (await api("/api/integrations")).telegram;
    let html = "";
    (st.pending_chats || []).forEach((c) => {
      html += `
        <div class="tg-chat pending">
          <span>⏳ ${esc(c.name || c.chat_id)}${c.username ? " (@" + esc(c.username) + ")" : ""} — approval pending</span>
          <span>
            <button class="pill-btn" data-approve="1" data-id="${esc(c.chat_id)}" data-name="${esc(c.name || "")}">✓ Approve</button>
            <button class="pill-btn" data-approve="0" data-id="${esc(c.chat_id)}">✕</button>
          </span>
        </div>`;
    });
    (st.approved_chats || []).forEach((c) => {
      html += `
        <div class="tg-chat approved">
          <span>✅ ${esc(c.name || c.chat_id)}${c.username ? " (@" + esc(c.username) + ")" : ""}</span>
          <button class="pill-btn" data-revoke="1" data-id="${esc(c.chat_id)}">revoke</button>
        </div>`;
    });
    box.innerHTML = html || '<p class="muted small">Bot banao, token save karo, phir apne phone se bot ko <b>/start</b> bhejo — approve yahan aayega.</p>';
    box.querySelectorAll("button[data-approve]").forEach((b) => {
      b.onclick = async () => {
        await api("/api/integrations/telegram/chats", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ chat_id: b.dataset.id, name: b.dataset.name, approve: b.dataset.approve === "1" }),
        });
        loadTgStatus();
        toast(b.dataset.approve === "1" ? "✅ chat approved" : "chat removed");
      };
    });
    box.querySelectorAll("button[data-revoke]").forEach((b) => {
      b.onclick = async () => {
        await api("/api/integrations/telegram/chats", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ chat_id: b.dataset.id, approve: false }),
        });
        loadTgStatus();
      };
    });
  } catch (e) {
    box.innerHTML = `<p class="muted small">${esc(e.message)}</p>`;
  }
}

// helpers
function debounce(fn, ms) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
}
export function fmtSize(bytes) {
  if (bytes == null) return "";
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)}K`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)}M`;
  return `${(bytes / 1024 ** 3).toFixed(1)}G`;
}

// ══════════════ Phase 6: Usage tab ══════════════
let usageDays = 7;

export async function renderUsage() {
  const chart = document.getElementById("usage-chart");
  if (!chart) return;
  try {
    const res = await api(`/api/usage?days=${usageDays}`);
    const t = res.totals || {};
    const chips = document.getElementById("usage-chips");
    if (chips) chips.innerHTML = `
      <div class="chip"><span>total tokens</span><b>${(t.total || 0).toLocaleString()}</b></div>
      <div class="chip"><span>prompt</span><b>${(t.prompt || 0).toLocaleString()}</b></div>
      <div class="chip"><span>completion</span><b>${(t.completion || 0).toLocaleString()}</b></div>
      <div class="chip"><span>LLM calls</span><b>${(t.calls || 0).toLocaleString()}</b></div>
      <div class="chip"><span>tasks</span><b>${(t.tasks || 0).toLocaleString()}</b></div>`;
    const days = res.days || [];
    if (!days.length) {
      chart.innerHTML = '<p class="muted">— no usage recorded yet —</p>';
    } else {
      const max = Math.max(...days.map((d) => (d.prompt || 0) + (d.completion || 0)), 1);
      chart.innerHTML = days.map((d) => {
        const tot = (d.prompt || 0) + (d.completion || 0);
        const h = Math.max(4, Math.round((tot / max) * 100));
        return `<div class="u-bar-wrap" title="${esc(d.date)}: ${tot.toLocaleString()} tok · ${d.tasks} task(s)">
          <div class="u-bar" style="height:${h}%"></div>
          <span class="u-bar-lbl">${esc(d.date.slice(5))}</span>
        </div>`;
      }).join("");
    }
    renderUsageTable("usage-models", res.by_model || [], (r) => `${esc(r.provider)}/${esc(r.model)}`);
    renderUsageTable("usage-agents", res.by_agent || [], (r) => esc(r.agent));
  } catch (e) {
    chart.innerHTML = `<p class="muted">⚠️ ${esc(e.message)}</p>`;
  }
}

function renderUsageTable(id, rows, label) {
  const el = document.getElementById(id);
  if (!el) return;
  if (!rows.length) { el.innerHTML = '<p class="muted small">—</p>'; return; }
  const max = Math.max(...rows.map((r) => (r.prompt || 0) + (r.completion || 0)), 1);
  el.innerHTML = rows.slice(0, 10).map((r) => {
    const tot = (r.prompt || 0) + (r.completion || 0);
    const pct = Math.round((tot / max) * 100);
    return `<div class="u-row">
      <div class="u-row-label mono">${label(r)}</div>
      <div class="u-row-bar"><div style="width:${pct}%"></div></div>
      <div class="u-row-val mono">${tot.toLocaleString()}</div>
    </div>`;
  }).join("");
}

export function initUsagePanel() {
  const sel = document.getElementById("usage-days");
  if (sel) {
    sel.value = String(usageDays);
    sel.onchange = () => { usageDays = parseInt(sel.value, 10) || 7; renderUsage(); };
  }
  document.getElementById("usage-refresh")?.addEventListener("click", () => renderUsage());
  document.getElementById("usage-clear")?.addEventListener("click", async () => {
    if (!confirm("Wipe ALL usage history?")) return;
    try {
      await api("/api/usage", { method: "DELETE" });
      toast("🗑 usage history cleared");
      renderUsage();
    } catch (e) { toast(e.message, "err"); }
  });
}

// ══════════════ Phase 5: Settings health panel (diagnostics + self-repair) ══════════════
export function initDiagnostics() {
  const runBtn = document.getElementById("diag-run");
  const deepBtn = document.getElementById("diag-deep");
  if (!runBtn) return;
  runBtn.addEventListener("click", () => runDiagnostics(false));
  deepBtn.addEventListener("click", () => runDiagnostics(true));
  const fixBtn = document.getElementById("diag-fix");
  if (fixBtn) fixBtn.addEventListener("click", confirmRepair);
}

async function runDiagnostics(deep) {
  const summary = document.getElementById("diag-summary");
  const list = document.getElementById("diag-list");
  const fixBtn = document.getElementById("diag-fix");
  if (!summary || !list) return;
  summary.innerHTML = `<div class="spinner" style="width:12px;height:12px;border:2px solid rgba(34,211,238,.25);border-top-color:var(--cyan);border-radius:50%;display:inline-block"></div> checking…`;
  list.innerHTML = "";
  if (fixBtn) fixBtn.style.display = "none";
  try {
    const res = await api(`/api/diagnostics${deep ? "?deep=1" : ""}`);
    const s = res.summary || { total: 0, failed: 0, failed_required: 0 };
    summary.innerHTML = res.ok
      ? `✅ <b>healthy</b> — ${s.total} checks · ${s.failed} warning(s) · ${esc(res.checked_at || "")}`
      : `❌ <b>${s.failed_required} required check(s) failing</b> (${s.failed} total) · ${esc(res.checked_at || "")}`;
    list.innerHTML = "";
    (res.checks || []).forEach((c) => {
      const row = document.createElement("div");
      row.className = "diag-row" + (c.ok ? "" : c.optional ? " warn" : " bad");
      const mark = c.ok ? "✅" : c.optional ? "⚠️" : "❌";
      const det = !c.ok && c.detail ? ` — ${esc(c.detail)}` : "";
      row.innerHTML = `<span class="d-mark">${mark}</span><div class="d-body"><b>${esc(c.label)}</b><span class="muted small">${det}</span></div>`;
      list.appendChild(row);
    });
    if (res.errors && res.errors.length) {
      const head = document.createElement("div");
      head.className = "muted small";
      head.style.margin = "10px 0 4px";
      head.textContent = `📋 last ${res.errors.length} log error(s):`;
      list.appendChild(head);
      res.errors.forEach((e) => {
        const row = document.createElement("div");
        row.className = "diag-row bad mono";
        row.style.fontSize = "10.5px";
        row.innerHTML = `<span class="d-mark">•</span><div class="d-body">${esc(e.slice(0, 160))}</div>`;
        list.appendChild(row);
      });
    }
    if (fixBtn) fixBtn.style.display = "inline-flex";
  } catch (e) {
    summary.textContent = "❌ " + e.message;
  }
}

async function confirmRepair() {
  // approval gate: list the repairs in a modal, POST approve:true only on confirm
  let repairs = [];
  try {
    repairs = (await api("/api/diagnostics/repair")).repairs || [];
  } catch (e) { toast(e.message, "err"); return; }
  const root = document.getElementById("modal-root");
  if (!root) return;
  root.innerHTML = `
    <div class="modal-back">
      <div class="modal approval-box">
        <h3>🔧 Self-repair — approve karo</h3>
        <p class="muted">Ye actions Nixie khud theek karne ke liye chalengi:</p>
        ${repairs.map((r) => `
          <div class="diag-row" style="margin:6px 0">
            <span class="d-mark">🔧</span>
            <div class="d-body"><b>${esc(r.label)}</b><br><span class="muted small">${esc(r.description)}</span></div>
          </div>`).join("")}
        <div class="m-actions">
          <button class="pill-btn danger" id="rep-deny">Cancel</button>
          <button class="grad-btn" id="rep-ok">Approve & Repair</button>
        </div>
      </div>
    </div>`;
  const close = () => (root.innerHTML = "");
  root.querySelector("#rep-deny").onclick = close;
  root.querySelector("#rep-ok").onclick = async () => {
    close();
    try {
      const res = await api("/api/diagnostics/repair", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approve: true, actions: repairs.map((r) => r.id) }),
      });
      const ran = res.ran || [];
      const failed = ran.filter((a) => !(res.results || {})[a]?.ok);
      toast(failed.length
        ? `🔧 repair: ${ran.length - failed.length} ok, ${failed.length} failed`
        : `🔧 ${ran.length} repair(s) done — report refresh ho raha hai`, failed.length ? "err" : "ok");
      runDiagnostics(false);
    } catch (e) { toast(e.message, "err"); }
  };
}
