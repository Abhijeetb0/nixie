// Panels: agents, memory, providers, tools, settings
import { api, toast, esc } from "./api.js";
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

// ═══════════════════════ AGENTS ═══════════════════════
export function renderAgents(agents, allTools, providers, callbacks) {
  const grid = document.getElementById("agents-grid");
  grid.innerHTML = "";
  document.getElementById("btn-new-agent").onclick = () => newAgentModal(allTools, providers, callbacks.reload);

  agents.forEach((a) => {
    const card = document.createElement("div");
    card.className = "card agent-card";
    const binding = a.model || "- / -";
    const [prov, model] = binding.includes("/") ? binding.split(" / ") : [binding, ""];

    const provOptions = providers
      .map((p) => `<option value="${p.name}" ${p.name === prov.trim() ? "selected" : ""}>${p.label}</option>`)
      .join("");

    card.innerHTML = `
      <div class="ac-head">
        <div class="ac-emoji">${a.emoji}</div>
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
      <div class="tools-line">${a.tools.slice(0, 12).map((x) => `<span class="t-chip">${x}</span>`).join("")}${a.tools.length > 12 ? `<span class="t-chip">+${a.tools.length - 12}</span>` : ""}</div>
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

    // details drawer
    const det = card.querySelector(".details-btn");
    det.addEventListener("click", async () => {
      let body = card.querySelector(".ac-detail");
      if (body) { body.remove(); det.textContent = "▾ " + t("agents.details"); return; }
      det.textContent = "▴ " + t("agents.details");
      body = document.createElement("div");
      body.className = "ac-detail";
      body.innerHTML = `
        <label class="muted" style="font-size:11px">SYSTEM PROMPT</label>
        <textarea class="ac-prompt" rows="6" ${a.custom ? "" : "disabled"}>${""}</textarea>
        ${a.custom ? '<button class="pill-btn save-prompt">💾 ' + t("agents.save") + "</button>" : "<p class='muted small'>Built-in agents ke prompt code me hain — custom agent banao toh edit kar sakte ho.</p>"}`;
      card.appendChild(body);
      const ta = body.querySelector("textarea");
      ta.value = a._prompt || "loading…";
      if (!a._prompt) {
        const full = await api("/api/agents");
        // fetch prompt via overview trick: we didn't expose prompt; show role instead
        ta.value = `# ${a.name}\n${a.role}\n\n(tools: ${a.tools.join(", ")})`;
      }
      body.querySelector(".save-prompt")?.addEventListener("click", async () => {
        await api(`/api/agents/${a.key}`, {
          method: "PATCH", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ system_prompt: ta.value }),
        });
        toast("💾 saved");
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
          <select id="na-prov" style="flex:1">${providers.map((p) => `<option value="${p.name}">${p.label}</option>`).join("")}</select>
          <input id="na-model" class="mono" style="flex:1" placeholder="llama-3.3-70b-versatile" />
        </div>
        <label>Tools</label>
        <div class="checks">${allTools.filter((x) => x !== "delegate").map((x) => `<label><input type="checkbox" value="${x}"> ${x}</label>`).join("")}</div>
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

// ═══════════════════════ MEMORY ═══════════════════════
export function renderMemory(memories, stats) {
  const chips = document.getElementById("mem-chips");
  chips.innerHTML = `<div class="chip"><span>total</span><b>${stats.total || 0}</b></div>` +
    Object.entries(stats).filter(([k]) => k !== "total").map(
      ([k, v]) => `<div class="chip"><span>${k}</span><b>${v}</b></div>`
    ).join("");

  const list = document.getElementById("mem-list");
  list.innerHTML = memories.length ? "" : `<li class="muted" style="border:none">— ${t("chat.empty").slice(0, 0) || "empty"} —</li>`;
  memories.forEach((m) => {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="kind-badge kind-${m.kind}">${m.kind}</span>
      <span class="val">${esc(m.value)}${m.key ? ` <span class="muted small">· ${esc(m.key)}</span>` : ""}</span>
      <span class="imp">★${Number(m.importance).toFixed(1)}</span>
      <button title="delete">✕</button>`;
    li.querySelector("button").onclick = async () => {
      await api(`/api/memory/${m.id}`, { method: "DELETE" });
      li.remove();
    };
    list.appendChild(li);
  });

  const search = document.getElementById("mem-search");
  search.oninput = debounce(async () => {
    const res = await api(`/api/memory?q=${encodeURIComponent(search.value)}`);
    renderMemory(res.memories, stats);
  }, 300);

  const addBtn = document.getElementById("mem-add-btn");
  addBtn.onclick = async () => {
    const value = document.getElementById("mem-value").value.trim();
    if (!value) return;
    await api("/api/memory", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: document.getElementById("mem-kind").value, value, importance: 3 }),
    });
    document.getElementById("mem-value").value = "";
    toast("🧠 saved");
    window.__nixieReload?.();
  };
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

// ═══════════════════════ PROVIDERS ═══════════════════════
export function renderProviders(providers, reload) {
  const grid = document.getElementById("providers-grid");
  grid.innerHTML = "";
  document.getElementById("btn-new-provider").onclick = () => newProviderModal(reload);

  providers.forEach((p) => {
    const card = document.createElement("div");
    card.className = "card provider-card";
    card.innerHTML = `
      <div class="pc-head">
        <h3>${p.label}</h3>
        <span class="key-badge ${p.has_key ? "key-ok" : "key-miss"}">${p.has_key ? "KEY ✓" : "NO KEY"}</span>
      </div>
      <div class="pc-url">${esc(p.base_url)}</div>
      <div class="pc-models">${p.models.slice(0, 8).map((m) => `<span class="t-chip">${esc(m)}</span>`).join("") || '<span class="muted small">no models listed</span>'}</div>
      <div class="pc-actions">
        <button class="pill-btn test">⚡ ${t("prov.test")}</button>
        <button class="pill-btn fetch">⇩ ${t("prov.fetch")}</button>
        ${p.custom ? '<button class="pill-btn rm" style="border-color:var(--red);color:var(--red)">🗑</button>' : ""}
      </div>`;
    card.querySelector(".test").onclick = async (e) => {
      const btn = e.target.closest("button");
      btn.textContent = "…";
      try {
        const res = await api(`/api/providers/${p.name}/test`, { method: "POST" });
        toast(res.ok ? `✅ ${p.label}: ${res.detail} (${res.latency_ms}ms)` : `❌ ${p.label}: ${res.detail}`, res.ok ? "ok" : "err", 5200);
      } catch (err) { toast(err.message, "err"); }
      btn.innerHTML = `⚡ ${t("prov.test")}`;
    };
    card.querySelector(".fetch").onclick = async (e) => {
      const btn = e.target.closest("button");
      btn.textContent = "…";
      try {
        const res = await api(`/api/providers/${p.name}/models`);
        if (res.models.length) {
          toast(`⇩ ${res.models.length} models: ${res.models.slice(0, 3).join(", ")}…`, "ok", 6000);
        } else toast("no models / key missing", "err");
      } catch (err) { toast(err.message, "err"); }
      btn.innerHTML = `⇩ ${t("prov.fetch")}`;
    };
    card.querySelector(".rm")?.addEventListener("click", async () => {
      if (!confirm(`Remove provider "${p.label}"?`)) return;
      await api(`/api/providers/${p.name}`, { method: "DELETE" });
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

// ═══════════════════════ TOOLS ═══════════════════════
export function renderToolStatus(tools) {
  const el = document.getElementById("tool-status");
  el.innerHTML = "";
  tools.forEach((tool) => {
    const chip = document.createElement("div");
    chip.className = "chip";
    chip.innerHTML = `<span class="dot ${tool.ok ? "on" : tool.name === "llm" ? "err" : "warn"}"></span>
      <span>${tool.label}</span><span class="muted small">${esc(tool.detail || "")}</span>`;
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
      const res = await api(`/api/fs/read?path=${encodeURIComponent(item.dataset.path)}`);
      if (res.ok) {
        const out = document.getElementById("media-result");
        out.hidden = false;
        out.textContent = `📄 ${item.dataset.path}\n\n${String(res.content).slice(0, 4000)}`;
        document.querySelector("#tab-tools").scrollIntoView();
      }
    }
  };
  function loadFiles() {
    const list = document.getElementById("fs-list");
    list.innerHTML = "<li class='muted'>…</li>";
    api(`/api/fs/list?path=${encodeURIComponent(fsPath.value)}`).then((res) => {
      list.innerHTML = "";
      const up = document.createElement("div");
      up.className = "fs-item";
      up.innerHTML = "📁 ..";
      up.onclick = () => { fsPath.value = res.parent || "~"; loadFiles(); };
      list.appendChild(up);
      res.entries.forEach((e2) => {
        const item = document.createElement("div");
        item.className = "fs-item";
        item.dataset.type = e2.type;
        item.dataset.path = (res.path.replace(/\/$/, "")) + "/" + e2.name;
        item.innerHTML = `${e2.type === "dir" ? "📁" : "📄"} <span>${esc(e2.name)}</span><span class="sz">${fmtSize(e2.size)}</span>`;
        list.appendChild(item);
      });
    }).catch((e) => { list.innerHTML = `<li class="muted">⚠️ ${e.message}</li>`; });
  }
  loadFiles();
}

// ═══════════════════════ SETTINGS ═══════════════════════
export function renderSettings(settings, providers, agents) {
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

  document.getElementById("set-headless").checked = s.browser_headless !== false;
  document.getElementById("set-headless").onchange = (e) =>
    api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ browser_headless: e.target.checked }) });

  document.getElementById("set-tts").checked = (s.tts || {}).enabled !== false;
  document.getElementById("set-tts").onchange = (e) =>
    api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tts: { enabled: e.target.checked } }) });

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
      new Audio(URL.createObjectURL(blob)).play();
    } catch (e) { toast(e.message, "err"); }
  };

  // model bindings
  const wrap = document.getElementById("model-bindings");
  wrap.innerHTML = "";
  Object.entries(s.bindings || {}).forEach(([key, b]) => {
    const agent = agents.find((a) => a.key === key);
    const row = document.createElement("div");
    row.className = "set-row";
    row.innerHTML = `
      <label>${agent ? agent.emoji + " " + key : key}</label>
      <div style="display:flex;gap:6px">
        <select class="mb-prov">${providers.map((p) => `<option value="${p.name}" ${p.name === b.provider ? "selected" : ""}>${p.label}</option>`).join("")}</select>
        <input class="mb-model search-input mono" style="width:170px" value="${esc(b.model)}" />
      </div>`;
    row.querySelector("select, input").addEventListener("change", async () => {
      await api(`/api/agents/${key}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ binding: { provider: row.querySelector(".mb-prov").value, model: row.querySelector(".mb-model").value } }),
      });
      toast("💾 routing saved");
    });
    wrap.appendChild(row);
  });

  document.getElementById("data-dir").textContent = "~/.nixie";
  document.getElementById("export-mem").onclick = async () => {
    const res = await api("/api/memory");
    const blob = new Blob([JSON.stringify(res.memories, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "nixie-memory.json";
    a.click();
  };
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
