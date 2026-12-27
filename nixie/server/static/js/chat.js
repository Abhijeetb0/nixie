// Chat — messages, voice, attachments, TTS, live status, tool chips, approvals
import { api, toast, esc } from "./api.js";
import { on } from "./ws.js";
import { t } from "./i18n.js";

let ttsOn = true;
let pendingFiles = [];
let recording = false;
let mediaRecorder = null;
let currentBubble = null; // {el, chipsEl, toolChips: Map}

export function initChat(onAgentSwitch) {
  const $ = (id) => document.getElementById(id);
  const input = $("chat-input");
  const messages = $("messages");
  const liveStatus = $("live-status");
  const fileInput = $("file-input");

  // ── agent dropdown
  const select = $("chat-agent");
  select.addEventListener("change", () => onAgentSwitch && onAgentSwitch(select.value));

  // ── send on Enter
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  });
  input.addEventListener("input", () => {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 140) + "px";
  });
  $("btn-send").addEventListener("click", send);

  // ── quick chips
  document.querySelectorAll(".qchip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.dataset.q;
      if (q.startsWith("Remember that ")) {
        input.value = q;
        input.focus();
        const put = (v) => { input.value = "Remember that " + v; input.focus(); };
        input.value = q;
        input.addEventListener("input", () => {}, { once: true });
        // simple prompt-style entry
        const val = prompt(t("chat.q2") + " — kya yaad rakhna hai?");
        if (val) { input.value = `yaad rakhna ki ${val}`; send(); }
      } else {
        input.value = q;
        send();
      }
    });
  });

  // ── TTS toggle
  $("tts-toggle").addEventListener("click", () => {
    ttsOn = !ttsOn;
    $("tts-toggle").classList.toggle("on", ttsOn);
    toast(ttsOn ? "🔊 Voice on" : "🔇 Voice off");
  });

  $("chat-clear").addEventListener("click", () => {
    messages.innerHTML = `<div class="empty-note">${t("chat.empty")}</div>`;
    currentBubble = null;
  });

  // ── attachments
  $("btn-attach").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    for (const f of fileInput.files) pendingFiles.push(f);
    fileInput.value = "";
    renderAttachList();
  });

  // ── voice recording
  $("btn-mic").addEventListener("click", toggleMic);

  // ── live events → status + tool chips
  on("agent_start", (e) => {
    setLive(`${e.emoji || "🤖"} <b>${esc(e.name || e.agent)}</b> ${t("status.working")}…`, true);
    ensureChipFor(e.agent, e.name);
  });
  on("tool_call", (e) => {
    setLive(`🔧 <b>${esc(e.tool)}</b> (${esc(e.agent)})`, true);
    addOrUpdateChip(e.agent, e.tool, "run");
  });
  on("tool_result", (e) => {
    addOrUpdateChip(e.agent, e.tool, e.ok ? "ok" : "err");
  });
  on("agent_done", (e) => {
    addOrUpdateChip(e.agent, null, "done");
  });
  on("memories_learned", (e) => {
    toast(`🧠 ${t("feed.learn")} ${e.count} memory`, "ok");
  });
  on("approval_requested", (e) => showApproval(e.approval));

  // ────────────────────────── send flow
  async function send() {
    const text = input.value.trim();
    if (!text && pendingFiles.length === 0) return;
    const agent = select.value;
    clearEmpty();

    addUserMsg(text, pendingFiles);

    const fd = new FormData();
    fd.append("message", text || "(see attachments)");
    fd.append("agent", agent);
    pendingFiles.forEach((f) => fd.append("files", f));
    pendingFiles = [];
    renderAttachList();
    input.value = "";
    input.style.height = "auto";

    // placeholder bubble with live status
    const av = agentMeta(agent);
    currentBubble = addAgentBubble(av);
    setLive(`${av.emoji} <b>${esc(av.name)}</b> ${t("status.thinking")}…`, true);

    try {
      const res = await api("/api/chat", { method: "POST", body: fd });
      finishBubble(currentBubble, res, av);
      if (res.ok !== false && ttsOn) speak(res.reply);
    } catch (err) {
      finishBubble(currentBubble, { reply: `⚠️ ${err.message}`, ok: false, tool_calls: [] }, av, true);
    } finally {
      setLive("", false);
      currentBubble = null;
    }
  }

  function agentMeta(key) {
    const opt = select.querySelector(`option[value="${key}"]`);
    const label = opt ? opt.textContent : key;
    const emoji = label.split(" ")[0];
    return { emoji: emoji || "🤖", name: label.replace(/^[^\s]+\s/, ""), key };
  }

  // ────────────────────────── DOM builders
  function clearEmpty() {
    const e = messages.querySelector(".empty-note");
    if (e) e.remove();
  }

  function addUserMsg(text, files) {
    const el = document.createElement("div");
    el.className = "msg user";
    let fileHtml = "";
    (files || []).forEach((f) => {
      fileHtml += `<div class="attach-chip">📎 ${esc(f.name)}</div>`;
    });
    el.innerHTML = `<div class="msg-av">🙋</div>
      <div class="msg-body"><div class="msg-meta"><span class="who">You</span></div>${esc(text)}${fileHtml}</div>`;
    messages.appendChild(el);
    scrollDown();
  }

  function addAgentBubble(av) {
    const el = document.createElement("div");
    el.className = "msg agent";
    el.innerHTML = `
      <div class="msg-av">${av.emoji}</div>
      <div class="msg-body">
        <div class="msg-meta"><span class="who">${esc(av.name)}</span><span class="thinking-dots">•••</span></div>
        <div class="chips"></div>
      </div>`;
    messages.appendChild(el);
    scrollDown();
    return { el, chipsEl: el.querySelector(".chips"), chips: new Map(), toolChips: new Map() };
  }

  function finishBubble(bubble, res, av, isError = false) {
    if (!bubble) return;
    const dots = bubble.el.querySelector(".thinking-dots");
    if (dots) dots.remove();
    if (res.model) {
      const meta = bubble.el.querySelector(".msg-meta");
      const m = document.createElement("span");
      m.className = "model";
      m.textContent = res.model;
      meta.appendChild(m);
    }
    // move tool chips up from live layer
    if (bubble.toolChips.size) {
      const holder = document.createElement("div");
      bubble.toolChips.forEach((c) => holder.appendChild(c));
      bubble.el.querySelector(".msg-body").insertBefore(holder, bubble.chipsEl);
    }
    const body = document.createElement("div");
    body.textContent = res.reply || (isError ? "error" : "(no reply)");
    bubble.el.querySelector(".msg-body").insertBefore(body, bubble.chipsEl);

    // attachments summary
    (res.attachments || []).forEach((a) => {
      const chip = document.createElement("div");
      chip.className = "attach-chip";
      chip.textContent = `${a.kind === "image" ? "🖼" : a.kind === "video" ? "🎬" : "🎙"} ${a.name}`;
      chip.title = a.summary || "";
      bubble.chipsEl.appendChild(chip);
    });

    // rating
    if (res.task_id && !isError) {
      const row = document.createElement("div");
      row.className = "rating-row";
      row.innerHTML = `<button data-r="5" title="Great">👍</button><button data-r="1" title="Bad">👎</button>`;
      row.querySelectorAll("button").forEach((b) => {
        b.addEventListener("click", async () => {
          row.querySelectorAll("button").forEach((x) => x.classList.remove("chosen"));
          b.classList.add("chosen");
          try {
            await api("/api/feedback", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ task_id: res.task_id, rating: parseInt(b.dataset.r) }),
            });
            toast("🧠 noted — Nixie will learn from this", "ok");
          } catch (e) { toast(e.message, "err"); }
        });
      });
      bubble.chipsEl.appendChild(row);
    }
    scrollDown();
  }

  // live tool chips (created before final response arrives)
  function ensureChipFor(agentKey, agentName) {
    if (!currentBubble) return;
    if (!currentBubble.toolChips.has(agentKey)) {
      const label = document.createElement("div");
      label.style.cssText = "font-size:11px;color:var(--muted);margin-top:6px";
      label.textContent = agentName || agentKey;
      currentBubble.toolChips.set(agentKey, label);
      currentBubble.chipsEl.appendChild(label);
    }
  }

  function addOrUpdateChip(agentKey, tool, state) {
    if (!currentBubble) return;
    const map = currentBubble.toolChips;
    if (tool === null) return; // agent done
    if (!map.has(agentKey)) ensureChipFor(agentKey, agentKey);
    const chip = document.createElement("div");
    chip.className = "tool-chip";
    chip.innerHTML = `
      <div class="tc-head"><span>🔧</span><b>${esc(tool)}</b>
        <span class="tc-status ${state}">${state === "run" ? "…" : state === "ok" ? "✓" : "✗"}</span></div>
      <div class="tc-body"><pre></pre></div>`;
    chip.querySelector(".tc-head").addEventListener("click", () => chip.classList.toggle("open"));
    map.get(agentKey).after(chip);
    map.set(agentKey + ":" + tool, chip);
    scrollDown();
  }

  function setLive(html, show) {
    if (!show) { liveStatus.classList.add("hidden"); return; }
    liveStatus.classList.remove("hidden");
    liveStatus.innerHTML = `<div class="spinner"></div><div>${html}</div>`;
  }

  // ────────────────────────── voice
  async function toggleMic() {
    if (recording) { mediaRecorder?.stop(); return; }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaRecorder = new MediaRecorder(stream);
      const chunks = [];
      mediaRecorder.ondataavailable = (e) => chunks.push(e.data);
      mediaRecorder.onstop = async () => {
        stream.getTracks().forEach((tk) => tk.stop());
        recording = false;
        $("btn-mic").classList.remove("rec");
        const blob = new Blob(chunks, { type: mediaRecorder.mimeType || "audio/webm" });
        if (blob.size < 800) return;
        toast("🎙 transcribing…");
        try {
          const fd = new FormData();
          fd.append("file", blob, "voice.webm");
          const res = await api("/api/voice/transcribe", { method: "POST", body: fd });
          input.value += (input.value ? " " : "") + res.text;
          input.focus();
        } catch (e) { toast(e.message, "err"); }
      };
      mediaRecorder.start();
      recording = true;
      $("btn-mic").classList.add("rec");
      toast("🎙 bolna shuru karo… dabao = stop");
    } catch (e) {
      toast("Mic not available: " + e.message, "err");
    }
  }

  // ────────────────────────── TTS
  async function speak(text) {
    if (!text || text.length > 3000) return;
    try {
      const res = await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (!res.ok) return;
      const blob = await res.blob();
      new Audio(URL.createObjectURL(blob)).play();
    } catch (_) { /* silent */ }
  }

  // ────────────────────────── approvals
  function showApproval(appr) {
    const root = document.getElementById("modal-root");
    root.innerHTML = `
      <div class="modal-back">
        <div class="modal approval-box">
          <h3>🛡 Approval chahiye</h3>
          <p class="muted">${esc(appr.summary || "")}</p>
          <div class="cmd">${esc(appr.detail || "")}</div>
          <div class="m-actions">
            <button class="pill-btn danger" id="appr-deny">Deny</button>
            <button class="grad-btn" id="appr-ok">Approve</button>
          </div>
        </div>
      </div>`;
    const close = () => (root.innerHTML = "");
    root.querySelector("#appr-ok").onclick = async () => {
      await api(`/api/approvals/${appr.id}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ approve: true }),
      });
      close();
    };
    root.querySelector("#appr-deny").onclick = async () => {
      await api(`/api/approvals/${appr.id}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ approve: false }),
      });
      close();
    };
  }

  function renderAttachList() {
    const list = $("attach-list");
    list.innerHTML = "";
    pendingFiles.forEach((f, i) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = `📎 ${f.name}`;
      const x = document.createElement("button");
      x.textContent = "✕";
      x.onclick = () => { pendingFiles.splice(i, 1); renderAttachList(); };
      chip.appendChild(x);
      list.appendChild(chip);
    });
  }

  function scrollDown() { messages.scrollTop = messages.scrollHeight; }

  return { setAgent: (key) => (select.value = key), getAgent: () => select.value };
}
