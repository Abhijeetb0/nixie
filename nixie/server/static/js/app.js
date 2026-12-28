// Nixie dashboard boot
import { api, toast, esc, safeStorage } from "./api.js";
import { on, connect } from "./ws.js";
import { applyI18n, setLang, t } from "./i18n.js";
import { renderGraph, setBusy, pulse } from "./graph.js";
import { initChat } from "./chat.js";
import { initVoice, voiceSupported } from "./voice.js";
import {
  renderAgents, renderMemory, renderFeedback, renderProviders, renderToolStatus,
  renderRequests, renderSession, renderSettings, initToolsPanel, initDiagnostics,
  renderUsage, initUsagePanel,
} from "./panels.js";

let OVERVIEW = null;
let serverStartedAt = null;
const busyAgents = new Set();

// ── tabs
const TITLES = {
  dashboard: ["Dashboard", "dash.sub"],
  chat: ["Chat", "chat.sub"],
  agents: ["Agents", "agents.sub"],
  requests: ["Requests", "req.sub"],
  memory: ["Memory", "memory.sub"],
  providers: ["Providers", "prov.sub"],
  usage: ["Usage", "usage.sub"],
  tools: ["Tools", "tools.sub"],
  settings: ["Settings", "set.general"],
};

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.tab));
});

function activateTab(name) {
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${name}`));
  const [title, subKey] = TITLES[name] || [name, ""];
  document.getElementById("tab-title").textContent = title;
  document.getElementById("tab-sub").textContent = t(subKey);
  document.getElementById("tab-sub").dataset.i18n = subKey;
  safeStorage.set("nixie-tab", name);
  if (name === "requests") renderRequests();
  if (name === "memory") renderSession();
  if (name === "usage") renderUsage();
}

// ── language toggle
document.getElementById("lang-toggle").addEventListener("click", async () => {
  const cur = safeStorage.get("nixie-lang") || "en";
  const next = cur === "en" ? "hi" : "en";
  setLang(next);
  document.getElementById("tab-sub").textContent = t(TITLES[currentTab()][1]);
  api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ language: next }) }).catch(() => {});
});

function currentTab() {
  return document.querySelector(".nav-btn.active")?.dataset.tab || "dashboard";
}

// ── boot
async function boot() {
  applyI18n();

  const chatApi = initChat(() => {});
  initToolsPanel();
  initVoiceUI(chatApi);
  initDiagnostics();
  initUsagePanel();

  await loadOverview();

  // populate chat agent dropdown
  fillAgentSelect();
  window.__nixieReload = loadOverview;

  // ws
  connect((ok) => {
    const dot = document.getElementById("ws-dot");
    const label = document.getElementById("ws-label");
    dot.className = `dot ${ok ? "on" : "off"}`;
    label.textContent = ok ? "live" : "offline";
  });

  on("*", (e) => addFeed(e));

  // live agent status — track busy per agent, only clear the one that's done
  on("agent_start", (e) => {
    busyAgents.add(e.agent);
    setBusy(e.agent, true, "…");
    updateActiveChip();
  });
  on("agent_done", (e) => {
    busyAgents.delete(e.agent);
    setBusy(e.agent, false);
    updateActiveChip();
  });
  on("tool_call", (e) => {
    pulse(e.agent);
    if (busyAgents.has(e.agent)) setBusy(e.agent, true, e.tool || "…");
  });
  on("task_done", (e) => {
    if (OVERVIEW) {
      OVERVIEW.tasks.total = (OVERVIEW.tasks.total || 0) + 1;
      document.getElementById("stat-tasks").textContent = OVERVIEW.tasks.total;
    }
    renderSession();
    // refresh the open requests tab so the new task appears
    if (currentTab() === "requests") renderRequests();
  });
  on("memories_learned", () => {
    loadOverview(false);
  });
  // Phase 6: a finished task's usage landed — refresh the Usage tab live
  on("usage_recorded", () => {
    if (currentTab() === "usage") renderUsage();
  });

  // graph node click → that agent's card
  renderGraphAndBind();

  // restore tab
  activateTab(safeStorage.get("nixie-tab") || "dashboard");

  // requests refresh button
  document.getElementById("req-refresh")?.addEventListener("click", () => renderRequests());

  // uptime timer — based on SERVER start time, not browser load
  setInterval(() => {
    const up = document.getElementById("stat-up");
    if (up && serverStartedAt) {
      const s = Math.max(0, Math.floor((Date.now() - serverStartedAt) / 1000));
      const h = Math.floor(s / 3600);
      const m = Math.floor((s % 3600) / 60);
      const sec = s % 60;
      up.textContent = h > 0
        ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`
        : `${m}:${String(sec).padStart(2, "0")}`;
    }
  }, 1000);

  // session clear
  document.getElementById("session-clear")?.addEventListener("click", async () => {
    await api("/api/session", { method: "DELETE" });
    renderSession();
    toast("💬 session memory saaf");
  });

  // feed clear
  document.getElementById("feed-clear").addEventListener("click", () => {
    document.getElementById("feed").innerHTML = "";
  });
}

function updateActiveChip() {
  const chip = document.getElementById("stat-active");
  if (!chip) return;
  if (!busyAgents.size) {
    chip.textContent = "—";
    return;
  }
  const a = OVERVIEW?.agents.find((x) => busyAgents.has(x.key));
  if (a) chip.textContent = a.emoji + " " + a.name.replace(" (Manager)", "");
}

// ── voice wake UI
function initVoiceUI(chatApi) {
  const btn = document.getElementById("wake-toggle");
  if (!btn) return;
  if (!voiceSupported()) {
    btn.title = "Wake word needs Chrome/Edge (or the desktop app)";
    btn.addEventListener("click", () => toast("🎤 Wake word ke liye Chrome/Edge ya Nixie app use karo", "err"));
    return;
  }
  const voice = initVoice({
    onVoiceMessage: (text) => {
      // jump to the chat tab so the user sees the exchange
      document.querySelector('.nav-btn[data-tab="chat"]')?.click();
      return chatApi.sendVoice(text);
    },
    onStateChange: (s) => {
      btn.classList.toggle("on", s !== "off");
    },
  });
  btn.addEventListener("click", () => {
    voice.toggle();
    safeStorage.set("nixie-wake", voice.enabled ? "on" : "off");
    const chk = document.getElementById("set-wake");
    if (chk) chk.checked = voice.enabled;
  });
  window.__nixieVoice = voice;
}

async function loadOverview(renderFeed = true) {
  try {
    OVERVIEW = await api("/api/overview");
    const { agents, providers, memory, tasks, settings, tools, feedback, uptime } = OVERVIEW;
    document.getElementById("ver-chip").textContent = "v" + OVERVIEW.version;
    if (uptime) serverStartedAt = uptime * 1000;

    // stats
    document.getElementById("stat-tasks").textContent = tasks.total || 0;
    document.getElementById("stat-mem").textContent = memory.total || 0;

    // llm status chip
    const llmOk = tools.find((x) => x.name === "llm")?.ok;
    const dot = document.getElementById("llm-dot");
    const label = document.getElementById("llm-label");
    if (dot && label) {
      dot.className = `dot ${llmOk ? "on" : "err"}`;
      label.textContent = llmOk ? "API ✓" : "NO API KEY";
    }

    // graph
    renderGraphAndBind();

    // panels
    const allToolsRes = await api("/api/agents");
    renderAgents(agents, allToolsRes.tools, providers, {
      reload: () => loadOverview(false),
      chatWith: (key) => {
        document.querySelector('.nav-btn[data-tab="chat"]').click();
        const sel = document.getElementById("chat-agent");
        sel.value = key;
      },
    });
    renderMemory((await api("/api/memory")).memories, memory);
    renderFeedback(feedback || []);
    renderProviders(providers, () => loadOverview(false));
    renderToolStatus(tools);
    renderSettings(settings, providers, agents, {
      onTtsChange: (on) => chatApi.setTts(on),
      onWakeChange: (on) => {
        if (on && window.__nixieVoice && !window.__nixieVoice.enabled) window.__nixieVoice.toggle();
        if (!on && window.__nixieVoice && window.__nixieVoice.enabled) window.__nixieVoice.toggle();
      },
    });
    fillAgentSelect();
    updateActiveChip();

    if (renderFeed) {
      const feed = document.getElementById("feed");
      feed.innerHTML = "";
      (OVERVIEW.events || []).slice(-40).reverse().forEach((e) => addFeed(e, true));
    }
  } catch (e) {
    toast("Overview load failed: " + e.message, "err");
  }
}

function renderGraphAndBind() {
  const container = document.getElementById("agent-graph");
  renderGraph(container, OVERVIEW?.agents || [], (key) => {
    // open the Agents tab and scroll to THAT agent's card
    document.querySelector('.nav-btn[data-tab="agents"]').click();
    const card = [...document.querySelectorAll("#agents-grid .agent-card")].find((c) => c.dataset.key === key);
    if (card) {
      card.scrollIntoView({ behavior: "smooth", block: "center" });
      card.style.borderColor = "var(--cyan)";
      setTimeout(() => { card.style.borderColor = ""; }, 1600);
    }
  });
}

function fillAgentSelect() {
  const sel = document.getElementById("chat-agent");
  const cur = sel.value || "manager";
  sel.innerHTML = `<option value="manager">🧚 Auto (Manager)</option>` +
    (OVERVIEW?.agents || []).filter((a) => a.key !== "manager" && a.enabled)
      .map((a) => `<option value="${a.key}">${a.emoji} ${esc(a.name)}</option>`).join("");
  sel.value = cur;
  if (!sel.value) sel.value = "manager";
}

// ── activity feed
function addFeed(e, silent = false) {
  const feed = document.getElementById("feed");
  if (!feed) return;
  const li = document.createElement("li");
  let icon = "•", text = "";
  switch (e.type) {
    case "task_start": icon = "🆕"; text = `<b>${t("feed.task")}</b> ${esc((e.title || "").slice(0, 60))}`; break;
    case "agent_start": icon = "🚀"; text = `<b>${esc(e.name || e.agent)}</b> ${t("status.working")}`; break;
    case "tool_call": icon = "🔧"; text = `<b>${esc(e.tool)}</b> · ${esc(e.agent)}`; break;
    case "tool_result": icon = e.ok ? "✅" : "❌"; text = `<b>${esc(e.tool)}</b> ${e.ok ? "ok" : "fail"}`; break;
    case "agent_done": icon = "🏁"; text = `<b>${esc(e.name || e.agent)}</b> ${t("feed.done")}`; break;
    case "task_done": icon = "✨"; text = `<b>${t("feed.done")}</b> (task #${e.task_id})`; break;
    case "memories_learned": icon = "🧠"; text = `${t("feed.learn")} ${e.count} yaad`; break;
    case "approval_requested": icon = "🛡"; text = `<b>approval</b> chahiye`; break;
    case "budget_handoff":
      icon = "🔄";
      text = `<b>budget handoff</b> ${esc(e.handoff_from)} → <b>${esc(e.handoff_to)}</b> (${(e.used || 0).toLocaleString()}/${(e.limit || 0).toLocaleString()} tok)`;
      break;
    case "loop_guard_triggered":
      icon = "🛑";
      text = `<b>${esc(e.tool)}</b> ${t("feed.guard") || "loop guard"}: ${esc((e.message || "").slice(0, 70))}`;
      break;
    case "model_fallback":
      icon = "🔀";
      text = `<b>${esc(e.agent)}</b> ${esc(e.from_provider)}/${esc(e.from_model)} → <b>${esc(e.provider)}/${esc(e.model)}</b>`;
      break;
    case "model_switched":
      icon = "🎚";
      text = `<b>${esc(e.agent)}</b> → ${esc(e.provider)}/${esc(e.model)} (${esc(e.scope)})`;
      break;
    case "plan_created":
      icon = "🧭";
      text = `<b>plan</b> ${esc((e.goal || "").slice(0, 60))} · ${e.steps ? e.steps.length : "?"} steps`;
      break;
    case "plan_step_start":
      icon = "🚀";
      text = `step <b>${esc(e.step)}</b> → ${esc(e.agent)} — ${esc((e.task || "").slice(0, 50))}`;
      break;
    case "plan_step_done":
      icon = "✅";
      text = `step <b>${esc(e.step)}</b> (${esc(e.agent)}) done · ${e.ms}ms`;
      break;
    case "plan_step_failed":
      icon = "⚠️";
      text = `step <b>${esc(e.step)}</b> (${esc(e.agent)}) ${e.skipped ? "skipped" : "failed"} — ${esc((e.error || "").slice(0, 60))}`;
      break;
    case "plan_done":
      icon = "🏁";
      text = `<b>plan done</b> — ${e.done} ok${e.failed ? `, ${e.failed} failed` : ""}${e.skipped ? `, ${e.skipped} skipped` : ""}`;
      break;
    case "task_usage": {
      icon = "🎟";
      const u = e.usage || {};
      const total = (u.prompt || 0) + (u.completion || 0);
      text = `task #${e.task_id}: ${(u.prompt || 0).toLocaleString()}+${(u.completion || 0).toLocaleString()} = <b>${total.toLocaleString()}</b> tokens`;
      break;
    }
    default: icon = "·"; text = esc(e.type);
  }
  const time = new Date((e.ts || 0) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  li.innerHTML = `<span>${icon}</span><div>${text}</div><span class="t">${time}</span>`;
  feed.prepend(li);
  while (feed.children.length > 80) feed.lastChild.remove();
}

boot();
