// Nixie dashboard boot
import { api, toast, esc } from "./api.js";
import { on, connect } from "./ws.js";
import { applyI18n, setLang, t } from "./i18n.js";
import { renderGraph, setBusy, pulse } from "./graph.js";
import { initChat } from "./chat.js";
import { renderAgents, renderMemory, renderFeedback, renderProviders, renderToolStatus, initToolsPanel, renderSettings } from "./panels.js";

let OVERVIEW = null;
const startedAt = Date.now();

// ────────────────── tabs
const TITLES = {
  dashboard: ["Dashboard", "dash.sub"],
  chat: ["Chat", "chat.sub"],
  agents: ["Agents", "agents.sub"],
  memory: ["Memory", "memory.sub"],
  providers: ["Providers", "prov.sub"],
  tools: ["Tools", "tools.sub"],
  settings: ["Settings", "set.general"],
};

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.tab));
});

function activateTab(name) {
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${name}`));
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  const [title, subKey] = TITLES[name] || [name, ""];
  document.getElementById("tab-title").textContent = title;
  document.getElementById("tab-sub").textContent = t(subKey);
  document.getElementById("tab-sub").dataset.i18n = subKey;
  localStorage.setItem("nixie-tab", name);
}

// ────────────────── language toggle
document.getElementById("lang-toggle").addEventListener("click", async () => {
  const cur = localStorage.getItem("nixie-lang") || "en";
  const next = cur === "en" ? "hi" : "en";
  setLang(next);
  document.getElementById("tab-sub").textContent = t(TITLES[currentTab()][1]);
  api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ language: next }) }).catch(() => {});
});

function currentTab() {
  return document.querySelector(".nav-btn.active")?.dataset.tab || "dashboard";
}

// ────────────────── boot
async function boot() {
  applyI18n();
  const chatApi = initChat(() => {});
  initToolsPanel();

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
  on("agent_start", (e) => {
    setBusy(e.agent, true, "…");
    setActiveAgent(e.agent);
    const chip = document.getElementById("stat-active");
    const a = OVERVIEW?.agents.find((x) => x.key === e.agent);
    if (chip && a) chip.textContent = a.emoji + " " + a.name.replace(" (Manager)", "");
  });
  on("agent_done", (e) => {
    setBusy(e.agent, false);
    setActiveAgent(null);
  });
  on("tool_call", (e) => pulse(e.agent));
  on("task_done", (e) => {
    if (OVERVIEW) {
      OVERVIEW.tasks.total = (OVERVIEW.tasks.total || 0) + 1;
      document.getElementById("stat-tasks").textContent = OVERVIEW.tasks.total;
    }
  });
  on("memories_learned", () => {
    loadOverview(false);
  });

  // graph node click → agents tab
  renderGraphAndBind();

  // restore tab
  activateTab(localStorage.getItem("nixie-tab") || "dashboard");

  // uptime timer
  setInterval(() => {
    const up = document.getElementById("stat-up");
    if (up) {
      const s = Math.floor((Date.now() - startedAt) / 1000);
      up.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    }
  }, 1000);

  // feed clear
  document.getElementById("feed-clear").addEventListener("click", () => {
    document.getElementById("feed").innerHTML = "";
  });
}

async function loadOverview(renderFeed = true) {
  try {
    OVERVIEW = await api("/api/overview");
    const { agents, providers, memory, tasks, settings, tools, feedback } = OVERVIEW;
    document.getElementById("ver-chip").textContent = "v" + OVERVIEW.version;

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
      reload: () => loadOverview(),
      chatWith: (key) => {
        document.querySelector('.nav-btn[data-tab="chat"]').click();
        const sel = document.getElementById("chat-agent");
        sel.value = key;
      },
    });
    renderMemory((await api("/api/memory")).memories, memory);
    renderFeedback(feedback || []);
    renderProviders(providers, () => loadOverview());
    renderToolStatus(tools);
    renderSettings(settings, providers, agents);
    fillAgentSelect();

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
    document.querySelector('.nav-btn[data-tab="agents"]').click();
    const card = [...document.querySelectorAll("#agents-grid .card")].find(() => true);
    if (card) card.scrollIntoView({ behavior: "smooth" });
    // could scroll to specific agent card in future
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

function setActiveAgent(key) {
  document.querySelectorAll(".a-node").forEach((n) => n.classList.remove("busy"));
  document.querySelectorAll(".edge").forEach((e) => e.classList.remove("active"));
  if (key) setBusy(key, true, "…");
}

// ────────────────── activity feed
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
    default: icon = "·"; text = esc(e.type);
  }
  const time = new Date((e.ts || 0) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  li.innerHTML = `<span>${icon}</span><div>${text}</div><span class="t">${time}</span>`;
  feed.prepend(li);
  while (feed.children.length > 80) feed.lastChild.remove();
}

boot();
