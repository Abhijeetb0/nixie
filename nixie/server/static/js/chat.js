// Chat — messages, voice, wake word, attachments, TTS, live status, tool chips, approvals
import { api, toast, esc } from "./api.js";
import { on } from "./ws.js";
import { t } from "./i18n.js";

let ttsOn = true;
let autoSend = true; // voice transcript auto-sends (settings.tts.auto_send)
let pendingFiles = [];
let recording = false;
let nativeRec = false; // server-side native recording active (mic fallback)
let mediaRecorder = null;
let currentAudio = null; // the audio element currently playing (stoppable)
let currentBubble = null; // {el, chipsEl, toolChips: Map, agents: Map}
let sending = false; // a chat POST is in flight (the ➤ button becomes ⏹)
let activeAbort = null; // AbortController of the in-flight chat request
let lastPayload = null; // {text, agent} — Retry resends this

// ────────────────────────── safe markdown (Phase 7)
// The reply is rendered as rich markdown, but ONLY after every character is
// HTML-escaped — agent output is never trusted, so <script> stays text.
function renderMarkdown(text) {
  let s = esc(text || "");
  const pres = [];
  // fenced code blocks are pulled out FIRST so inline rules never touch them
  s = s.replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    pres.push(code.replace(/^\n+|\n+$/g, ""));
    return `\u0000PRE${pres.length - 1}\u0000`;
  });
  s = s.replace(/`([^`\n]+)`/g, '<code class="md-code">$1</code>');
  s = s.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<i>$2</i>");
  // links: [label](https://…) — the URL is already HTML-escaped above, so it
  // cannot break out of the href attribute; javascript: URLs never match
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  s = s.replace(/^### (.+)$/gm, '<div class="md-h3">$1</div>');
  s = s.replace(/^## (.+)$/gm, '<div class="md-h2">$1</div>');
  s = s.replace(/^# (.+)$/gm, '<div class="md-h1">$1</div>');
  s = s.replace(/^[-*] (.+)$/gm, '<div class="md-li">• $1</div>');
  s = s.replace(/\u0000PRE(\d+)\u0000/g, (_, i) => `<pre class="md-pre">${pres[+i]}</pre>`);
  s = s.replace(/\n/g, "<br>");
  return s;
}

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
  $("btn-send").addEventListener("click", () => {
    // while a request is in flight the ➤ button is a ⏹ stop button
    if (sending) { activeAbort?.abort(); return; }
    send();
  });

  // ── quick chips
  document.querySelectorAll(".qchip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.dataset.q;
      if (q.startsWith("Remember that ")) {
        const val = prompt(t("chat.q2") + " — kya yaad rakhna hai?");
        if (val) { input.value = `yaad rakhna ki ${val}`; send(); }
      } else {
        input.value = q;
        send();
      }
    });
  });

  // ── TTS toggle (kept in sync with settings.tts.enabled)
  $("tts-toggle").addEventListener("click", () => {
    setTts(!ttsOn);
    api("/api/settings", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tts: { enabled: ttsOn } }),
    }).catch(() => {});
    toast(ttsOn ? "🔊 Voice on" : "🔇 Voice off");
  });
  api("/api/settings").then((s) => {
    const tts = s.settings?.tts || {};
    setTts(tts.enabled !== false);
    setAutoSend(tts.auto_send !== false);
  }).catch(() => {});

  // ── voice auto-send toggle (transcript sends immediately vs fills the input)
  const autoBtn = $("voice-auto");
  function setAutoSend(v) {
    autoSend = !!v;
    if (autoBtn) {
      autoBtn.classList.toggle("on", autoSend);
      autoBtn.title = autoSend ? "Voice auto-send ON" : "Voice auto-send OFF";
    }
  }
  if (autoBtn) autoBtn.addEventListener("click", () => {
    setAutoSend(!autoSend);
    api("/api/settings", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tts: { auto_send: autoSend } }),
    }).catch(() => {});
    toast(autoSend ? "⚡ Voice auto-send on" : "✋ Auto-send off — transcript input me aayega");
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
    ensureAgentSection(e.agent, e.name);
  });
  on("tool_call", (e) => {
    setLive(`🔧 <b>${esc(e.tool)}</b> (${esc(e.agent)})`, true);
    addOrUpdateChip(e.agent, e.tool, "run", e.args || "");
  });
  on("tool_result", (e) => {
    addOrUpdateChip(e.agent, e.tool, e.ok ? "ok" : "err", e.preview || "");
  });
  // ── live plan progress (planner running a parallel DAG)
  on("plan_created", (e) => {
    setLive(`🧭 <b>plan ready</b> — ${e.steps ? e.steps.length : "?"} steps, independent ones run in parallel`, true);
  });
  on("plan_step_start", (e) => {
    setLive(`🧭 step <b>${esc(e.step)}</b> → ${esc(e.agent)}…`, true);
    addOrUpdateChip(e.agent || "plan", `step ${e.step}`, "run", e.task || "");
  });
  on("plan_step_done", (e) => {
    addOrUpdateChip(e.agent || "plan", `step ${e.step}`, "ok", e.summary || "");
  });
  on("plan_step_failed", (e) => {
    addOrUpdateChip(e.agent || "plan", `step ${e.step}`, "err", e.error || "skipped");
  });
  on("agent_done", (e) => {
    markAgentDone(e.agent);
  });
  on("memories_learned", (e) => {
    toast(`🧠 ${t("feed.learn")} ${e.count} memory`, "ok");
  });
  on("approval_requested", (e) => showApproval(e.approval));

  // ────────────────────────── send flow
  async function send(voice = false) {
    const text = input.value.trim();
    if (!text && pendingFiles.length === 0) return;
    const agent = select.value;
    clearEmpty();

    addUserMsg(text, pendingFiles);
    lastPayload = { text, agent };

    const fd = new FormData();
    fd.append("message", text || "(see attachments)");
    fd.append("agent", agent);
    fd.append("voice", voice ? "true" : "false");
    pendingFiles.forEach((f) => fd.append("files", f));
    pendingFiles = [];
    renderAttachList();
    input.value = "";
    input.style.height = "auto";

    // placeholder bubble with live status
    const av = agentMeta(agent);
    currentBubble = addAgentBubble(av);
    setLive(`${av.emoji} <b>${esc(av.name)}</b> ${t("status.thinking")}…`, true);

    // Phase 7: cancellable request + hard timeout + stop/retry UX
    const sendBtn = $("btn-send");
    sending = true;
    sendBtn.textContent = "⏹";
    sendBtn.title = "Stop request";
    activeAbort = new AbortController();
    let timedOut = false;
    const hardTimer = setTimeout(() => { timedOut = true; activeAbort?.abort(); }, 5 * 60 * 1000);
    try {
      const res = await api("/api/chat", { method: "POST", body: fd, signal: activeAbort.signal });
      finishBubble(currentBubble, res, av);
      if (res.ok !== false && (ttsOn || voice)) {
        // ttsOn speaks TYPED replies too — not just voice ones
        if (res.audio_url) playAudio(res.audio_url);
        else if (res.reply) speak(res.reply);
      }
    } catch (err) {
      const aborted = err.name === "AbortError";
      const msg = aborted
        ? (timedOut
            ? "⏱ 5 min ho gaye — request rok diya. Task server pe chal raha tha, answer Requests tab me milega."
            : "⏹ Stopped — the task may still finish on the server; check the Requests tab.")
        : `⚠️ ${err.message}`;
      finishBubble(currentBubble, { reply: msg, ok: false, tool_calls: [], aborted: true }, av, true);
      showErrorBanner(msg, aborted);
    } finally {
      clearTimeout(hardTimer);
      sending = false;
      activeAbort = null;
      sendBtn.textContent = "➤";
      sendBtn.title = "Send";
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
    return { el, chipsEl: el.querySelector(".chips"), toolChips: new Map(), agents: new Map() };
  }

  function finishBubble(bubble, res, av, isError = false) {
    if (!bubble) return;
    const dots = bubble.el.querySelector(".thinking-dots");
    if (dots) dots.remove();
    const modelBits = [res.model, res.provider].filter(Boolean).join(" · ");
    const meta = bubble.el.querySelector(".msg-meta");
    if (modelBits) {
      const m = document.createElement("span");
      m.className = "model";
      m.textContent = modelBits;
      meta.appendChild(m);
    }
    // 🔊 speak this reply (click again to stop)
    if (res.reply && !isError) {
      const sp = document.createElement("button");
      sp.className = "speak-btn";
      sp.title = "Read this out loud";
      sp.textContent = "🔊";
      sp.addEventListener("click", () => {
        if (sp.classList.contains("playing")) { stopSpeaking(); return; }
        speak(res.reply, sp);
      });
      meta.appendChild(sp);
    }
    // 🎟 token badge (Phase 6) — what this task cost
    const u = res.usage;
    if (u && ((u.prompt || 0) + (u.completion || 0)) > 0) {
      const b = document.createElement("span");
      b.className = "tok-badge";
      const tot = (u.prompt || 0) + (u.completion || 0);
      b.textContent = tot >= 1000 ? `🎟 ${(tot / 1000).toFixed(1)}K tok` : `🎟 ${tot} tok`;
      b.title = `prompt ${(u.prompt || 0).toLocaleString()} + completion ${(u.completion || 0).toLocaleString()} · ${u.calls || 0} LLM call(s)`;
      meta.appendChild(b);
    }
    // ⚠/❌ status badges (Phase 7) — partial/failed at a glance
    if (!isError) {
      const flags = [];
      if (res.partial) flags.push(["⚠ partial", "warn"]);
      if (res.ok === false) flags.push(["❌ failed", "bad"]);
      flags.forEach(([txt, cls]) => {
        const f = document.createElement("span");
        f.className = `status-badge ${cls}`;
        f.textContent = txt;
        meta.appendChild(f);
      });
    }
    const body = document.createElement("div");
    const reply = res.reply || (isError ? "error" : "(no reply)");
    if (isError) {
      body.textContent = reply;
    } else {
      // safe markdown: everything was escaped inside renderMarkdown first
      body.innerHTML = renderMarkdown(reply);
      body.classList.add("md-rendered");
    }
    bubble.el.querySelector(".msg-body").insertBefore(body, bubble.chipsEl);

    // 🔄 retry (Phase 7) — resend the last payload from the failed bubble
    if (isError && lastPayload) {
      const retry = document.createElement("button");
      retry.className = "pill-btn retry-btn";
      retry.textContent = "🔄 Retry";
      retry.addEventListener("click", () => {
        input.value = lastPayload.text;
        send();
      });
      bubble.chipsEl.appendChild(retry);
    }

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

  // live tool chips — ONE chip per tool call, updated in place as results arrive
  function ensureAgentSection(agentKey, agentName) {
    if (!currentBubble || currentBubble.agents.has(agentKey)) return currentBubble?.agents.get(agentKey);
    const wrap = document.createElement("div");
    wrap.className = "agent-chip-group";
    const label = document.createElement("div");
    label.className = "agent-chip-label";
    label.textContent = agentName || agentKey;
    wrap.appendChild(label);
    currentBubble.chipsEl.appendChild(wrap);
    currentBubble.agents.set(agentKey, wrap);
    return wrap;
  }

  function addOrUpdateChip(agentKey, tool, state, detail = "") {
    if (!currentBubble || !tool) return;
    const key = `${agentKey}:${tool}:${currentBubble.agents.size}:${Date.now()}`; // unique per call
    const map = currentBubble.toolChips;
    // find a running chip for the same agent+tool (a call in flight)
    let chip = null;
    for (const [k, c] of map) {
      if (k.startsWith(`${agentKey}:${tool}:`) && c.dataset.state === "run") { chip = c; map.delete(k); break; }
    }
    if (!chip) {
      const section = ensureAgentSection(agentKey, agentKey);
      if (!section) return;
      chip = document.createElement("div");
      chip.className = "tool-chip";
      chip.dataset.state = state;
      chip.innerHTML = `
        <div class="tc-head"><span>🔧</span><b>${esc(tool)}</b>
          <span class="tc-status ${state}">${state === "run" ? "…" : state === "ok" ? "✓" : "✗"}</span></div>
        <div class="tc-body"><pre></pre></div>`;
      chip.querySelector(".tc-head").addEventListener("click", () => chip.classList.toggle("open"));
      section.appendChild(chip);
      scrollDown();
    }
    chip.dataset.state = state;
    const st = chip.querySelector(".tc-status");
    st.className = `tc-status ${state}`;
    st.textContent = state === "run" ? "…" : state === "ok" ? "✓" : "✗";
    const pre = chip.querySelector("pre");
    if (detail && pre && !pre.textContent) pre.textContent = String(detail).slice(0, 600);
  }

  function markAgentDone(agentKey) {
    if (!currentBubble) return;
    // flip any still-running chips of this agent to a neutral state
    for (const [, c] of currentBubble.toolChips) {
      if (c.dataset.state === "run" && c.closest(".agent-chip-group") === currentBubble.agents.get(agentKey)) {
        c.dataset.state = "done";
      }
    }
  }

  function setLive(html, show) {
    if (!show) { liveStatus.classList.add("hidden"); return; }
    liveStatus.classList.remove("hidden");
    liveStatus.innerHTML = `<div class="spinner"></div><div>${html}</div>`;
  }

  // dismissible error/timeout banner at the top of the chat (Phase 7)
  function showErrorBanner(msg, isWarn = false) {
    let banner = document.getElementById("chat-error-banner");
    if (!banner) {
      banner = document.createElement("div");
      banner.id = "chat-error-banner";
      const wrap = document.querySelector(".chat-wrap");
      wrap.insertBefore(banner, wrap.firstChild);
    }
    banner.className = `chat-banner ${isWarn ? "warn" : "err"}`;
    banner.innerHTML = `<span>${esc(msg)}</span><button title="Dismiss">✕</button>`;
    banner.querySelector("button").onclick = () => banner.remove();
  }

  // ────────────────────────── voice recording (push to talk + native fallback)
  async function toggleMic() {
    if (recording) {
      if (nativeRec) { stopNative(); return; }
      mediaRecorder?.stop();
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaRecorder = new MediaRecorder(stream);
      const chunks = [];
      mediaRecorder.ondataavailable = (e) => chunks.push(e.data);
      mediaRecorder.onstop = async () => {
        stream.getTracks().forEach((tk) => tk.stop());
        recording = false;
        $("btn-mic").classList.remove("rec");
        // the recorder's actual container: Chrome=audio/webm, Firefox=audio/ogg,
        // Safari=audio/mp4 — the extension must match or the server-side
        // transcoder gets a file whose name lies about its format
        const mime = (mediaRecorder && mediaRecorder.mimeType) || "audio/webm";
        const blob = new Blob(chunks, { type: mime });
        if (blob.size < 800) return;
        const ext = mime.includes("ogg") ? "ogg" : mime.includes("mp4") ? "m4a" : "webm";
        toast("🎙 transcribing…");
        try {
          const fd = new FormData();
          fd.append("file", blob, `voice.${ext}`);
          const res = await api("/api/voice/transcribe", { method: "POST", body: fd });
          handleTranscript(res.text);
        } catch (e) { toast(e.message, "err"); }
      };
      mediaRecorder.start();
      recording = true;
      $("btn-mic").classList.add("rec");
      toast("🎙 bolna shuru karo… dabao = stop");
    } catch (e) {
      // browser mic denied/unavailable (pywebview/WebKit2 often refuses) —
      // fall back to the SERVER recording natively (sounddevice/arecord)
      startNative();
    }
  }

  async function startNative() {
    try {
      await api("/api/voice/record/start", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      nativeRec = true;
      recording = true;
      $("btn-mic").classList.add("rec");
      toast("🎙 native mic recording… click = stop");
    } catch (e) {
      toast("Mic unavailable: " + e.message, "err");
    }
  }

  async function stopNative() {
    nativeRec = false;
    recording = false;
    $("btn-mic").classList.remove("rec");
    try {
      const r = await api("/api/voice/record/stop", { method: "POST" });
      const blob = await (await fetch(r.audio_url)).blob();
      if (blob.size < 800) { toast("🎙 recording too short", "err"); return; }
      toast("🎙 transcribing…");
      const fd = new FormData();
      fd.append("file", blob, "voice.wav");
      const res = await api("/api/voice/transcribe", { method: "POST", body: fd });
      handleTranscript(res.text);
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function handleTranscript(text) {
    const clean = (text || "").trim();
    if (!clean) return;
    if (autoSend) { input.value = clean; send(true); }
    else { input.value += (input.value ? " " : "") + clean; input.focus(); }
  }

  // ────────────────────────── TTS
  function playAudio(url) {
    // media_speak / voice replies come back as a server URL
    stopSpeaking();
    const audio = new Audio(url);
    currentAudio = audio;
    audio.onended = audio.onerror = () => { if (currentAudio === audio) currentAudio = null; };
    // autoplay errors are NOT swallowed — the user must know why it's silent
    audio.play().catch(() => toast("🔇 Autoplay blocked — dashboard par click karke dobara try karo", "err"));
  }

  function stopSpeaking() {
    if (currentAudio) {
      try { currentAudio.pause(); } catch (_) { /* already gone */ }
      currentAudio = null;
    }
    document.querySelectorAll(".speak-btn.playing").forEach((b) => b.classList.remove("playing"));
  }

  async function speak(text, btn = null) {
    if (!text) return;
    stopSpeaking();
    try {
      const res = await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (!res.ok) {
        toast("🔇 TTS failed (server offline voice missing?)", "err");
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      currentAudio = audio;
      if (btn) btn.classList.add("playing");
      audio.onended = () => {
        URL.revokeObjectURL(url);
        if (currentAudio === audio) currentAudio = null;
        btn && btn.classList.remove("playing");
      };
      audio.onerror = () => {
        URL.revokeObjectURL(url);
        if (currentAudio === audio) currentAudio = null;
        btn && btn.classList.remove("playing");
      };
      audio.play().catch(() => {
        URL.revokeObjectURL(url);
        if (currentAudio === audio) currentAudio = null;
        btn && btn.classList.remove("playing");
        toast("🔇 Autoplay blocked — dashboard par click karke dobara try karo", "err");
      });
    } catch (e) {
      toast("🔇 TTS failed: " + (e.message || e), "err");
    }
  }

  function setTts(on) {
    ttsOn = !!on;
    $("tts-toggle").classList.toggle("on", ttsOn);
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

  return {
    setAgent: (key) => (select.value = key),
    getAgent: () => select.value,
    setTts,
    setAutoSend,
    stopSpeaking,
    // used by the wake-word loop: fills input, sends with voice reply
    sendVoice: (text) => { input.value = text; return send(true); },
  };
}
