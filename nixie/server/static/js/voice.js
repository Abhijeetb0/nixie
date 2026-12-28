// Voice wake + hands-free conversation loop
// Say "Hey Nixie" / "Hello Nixie" / "Nixie" — Nixie wakes, listens to your
// sentence, sends it to the crew, and speaks the answer back. She keeps
// listening for follow-ups until you say "so jao"/"sleep"/"stop listening".
// Uses the browser's Web Speech API (Chrome/Edge/pywebview).
import { toast, safeStorage } from "./api.js";

const WAKE_RE = /\b(?:hey|hello|hi|aye|oye)?\s*nixie\b/i;
const SLEEP_RE = /\b(?:so\s+jao|sleep|stop\s+listening|band\s+karo|chup\s+ho\s+jao|that'?s all|bas)\b/i;

export function voiceSupported() {
  return Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
}

export function initVoice({ onVoiceMessage, onStateChange }) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return { supported: false, enabled: false, toggle: () => {} };

  let enabled = false;
  let awake = false; // false = listening for wake word, true = capturing command
  let rec = null;
  let silenceTimer = null;
  let lastFinal = "";
  let busy = false; // true while Nixie is thinking/speaking

  const chip = document.getElementById("wake-chip");

  function setState(s) {
    if (chip) {
      chip.classList.toggle("hidden", s === "off");
      chip.querySelector("span:last-child").textContent =
        s === "awake" ? "🎤 Nixie is listening…" : "🎤 wake word on";
    }
    onStateChange && onStateChange(s);
  }

  function startRec() {
    if (!enabled) return;
    try {
      rec = new SR();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = "en-IN";
      rec.onresult = (e) => {
        for (let i = e.resultIndex; i < e.results.length; i++) {
          const r = e.results[i];
          if (r.isFinal) handleFinal(r[0].transcript.trim());
        }
      };
      rec.onerror = (e) => {
        if (e.error === "not-allowed") {
          toast("🎤 Mic permission denied — browser me allow karo", "err");
          disable();
        }
      };
      rec.onend = () => {
        // Chrome stops after a pause — restart while enabled
        if (enabled) setTimeout(() => startRec(), 350);
      };
      rec.start();
    } catch (_) { /* already started */ }
  }

  function handleFinal(text) {
    if (!text || busy) return;
    if (!awake) {
      const m = text.match(WAKE_RE);
      if (m) {
        awake = true;
        lastFinal = "";
        setState("awake");
        // a command may follow in the SAME utterance: "hey nixie what time is it"
        const rest = text.slice(m.index + m[0].length).replace(/^[\s,.:—-]+/, "");
        if (rest && rest.split(/\s+/).length >= 2) sendUtterance(rest);
      }
      return;
    }
    // awake: accumulate the sentence
    lastFinal += (lastFinal ? " " : "") + text;
    clearTimeout(silenceTimer);
    silenceTimer = setTimeout(() => {
      const utterance = lastFinal.trim();
      lastFinal = "";
      if (!utterance) return;
      if (SLEEP_RE.test(utterance)) {
        awake = false;
        setState("on");
        toast("😴 Wake word pe wapas — 'Hey Nixie' bolo jab zaroorat ho");
        return;
      }
      sendUtterance(utterance);
    }, 1100);
  }

  async function sendUtterance(text) {
    if (busy) return;
    busy = true;
    setState("thinking");
    try {
      await onVoiceMessage(text);
    } finally {
      busy = false;
      if (enabled) setState("awake"); // keep the conversation going
    }
  }

  function enable() {
    enabled = true;
    awake = false;
    setState("on");
    startRec();
    toast("🎤 Wake word ON — bolo 'Hey Nixie' ya 'Hello Nixie'", "ok", 5000);
  }

  function disable() {
    enabled = false;
    awake = false;
    setState("off");
    try { rec && rec.stop(); } catch (_) {}
    const chipEl = document.getElementById("wake-chip");
    if (chipEl) chipEl.classList.add("hidden");
    toast("🔇 Wake word off");
  }

  function toggle() {
    if (enabled) disable();
    else enable();
  }

  // restore saved preference (but never auto-start without a user gesture —
  // some browsers block audio start before interaction)
  if (safeStorage.get("nixie-wake") === "on") {
    // wait for first click anywhere, then start
    const kick = () => {
      if (safeStorage.get("nixie-wake") === "on") enable();
      document.removeEventListener("click", kick);
    };
    document.addEventListener("click", kick, { once: true });
  }

  return { supported: true, get enabled() { return enabled; }, toggle, enable, disable, setBusy: (b) => { busy = b; } };
}
