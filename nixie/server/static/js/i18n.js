// Nixie i18n — English + Hinglish
import { safeStorage } from "./api.js";

export const STRINGS = {
  en: {
    "nav.dash": "Dashboard", "nav.chat": "Chat", "nav.agents": "Agents", "nav.memory": "Memory",
    "nav.requests": "Requests", "nav.providers": "Providers", "nav.tools": "Tools", "nav.settings": "Settings",
    "dash.sub": "Live view of your agent crew",
    "dash.crew": "The Crew", "dash.live": "live activity", "dash.tasks": "Tasks", "dash.mem": "Memories",
    "dash.active": "Active", "dash.up": "Uptime", "dash.activity": "Activity", "dash.clear": "clear",
    "chat.agent": "Agent", "chat.voice": "Voice", "chat.clear": "Clear",
    "chat.sub": "Talk to the crew — type, speak or attach a file",
    "chat.empty": "( ◕‿◕ )  Ask me anything — type, speak or attach a file!",
    "chat.placeholder": "Ask anything… (Enter = send, Shift+Enter = new line)",
    "chat.q1": "👀 Look at my screen", "chat.q2": "🧠 Remember that…", "chat.q3": "💻 System info", "chat.q4": "🔍 Research",
    "chat.wake": "Hey Nixie", "chat.wakeOn": "Wake word listening — say 'Hey Nixie'", "chat.wakeOff": "Wake word off",
    "agents.sub": "Every agent in detail — swap models, toggle on/off, chat directly, or build new ones",
    "agents.new": "New Agent", "agents.chat": "Chat", "agents.details": "Details", "agents.tasks": "tasks",
    "agents.custom": "custom", "agents.delete": "Delete", "agents.save": "Save", "agents.cancel": "Cancel",
    "memory.add": "Add memory", "memory.ph": "e.g. I prefer concise answers",
    "memory.save": "Save", "memory.title": "Long-term memory", "memory.search": "Search…",
    "memory.sub": "What Nixie remembers — and keeps learning",
    "memory.learning": "Learning log", "memory.session": "Current session (this conversation)",
    "memory.sessionEmpty": "No conversation yet this session — say something to Nixie!",
    "memory.clearSession": "Clear session",
    "req.sub": "Every request the crew has handled — click one for the full story",
    "req.all": "All", "req.open": "Open",
    "prov.sub": "Any API — Groq, OpenAI, OpenRouter, Ollama… anything OpenAI-compatible",
    "prov.add": "Add Provider", "prov.test": "Test", "prov.fetch": "Fetch models", "prov.remove": "Remove",
    "tools.screen": "Screen", "tools.capture": "Capture", "tools.screenq": "Ask something about the screen…",
    "tools.ask": "Ask", "tools.media": "Media Lab", "tools.mediasub": "Audio → text • Video → understanding • Image → description",
    "tools.files": "Files", "tools.sub": "Everything the agents can touch — screen, media, filesystem",
    "set.general": "General", "set.lang": "Language", "set.reflect": "Auto-learn after tasks",
    "set.health": "System health", "set.drun": "Run", "set.ddeep": "Deep", "set.dfix": "Repair",
    "set.preset": "Performance preset",
    "set.shell": "Shell mode", "set.routing": "Task routing", "set.headless": "Browser headless", "set.voice": "Voice",
    "set.tts": "Speak replies", "set.voicev": "Voice", "set.test": "🔊 Test",
    "set.models": "Model routing", "set.budget": "Token budget / task", "set.budgetHint": "Nixie stops a task after this many tokens (0 = no limit)", "set.data": "Data", "set.export": "Export memory JSON",
    "set.integrations": "Integrations",
    "nav.usage": "Usage", "usage.sub": "Token spend per day / model / agent — the whole crew's bill",
    "usage.daily": "Daily tokens",
    "feed.task": "new task", "feed.done": "finished", "feed.tool": "tool", "feed.learn": "learned",
    "status.thinking": "thinking", "status.working": "working", "status.idle": "idle",
  },
  hi: {
    "nav.dash": "Dashboard", "nav.chat": "Baat-Cheet", "nav.agents": "Agents", "nav.memory": "Yaadein",
    "nav.requests": "Requests", "nav.providers": "API Providers", "nav.tools": "Tools", "nav.settings": "Settings",
    "dash.sub": "Tumhare agent crew ka live nazara",
    "dash.crew": "Hamari Team", "dash.live": "live activity", "dash.tasks": "Tasks", "dash.mem": "Yaadein",
    "dash.active": "Active", "dash.up": "Uptime", "dash.activity": "Activity", "dash.clear": "saaf",
    "chat.agent": "Agent", "chat.voice": "Awaaz", "chat.clear": "Saaf",
    "chat.sub": "Crew se baat karo — likho, bolo ya file bhejo",
    "chat.empty": "( ◕‿◕ )  Kuch bhi poochho — likho, bolo ya file bhejo!",
    "chat.placeholder": "Kuch bhi poochho… (Enter = bhejo, Shift+Enter = nayi line)",
    "chat.q1": "👀 Screen dekho", "chat.q2": "🧠 Yaad rakho…", "chat.q3": "💻 System info", "chat.q4": "🔍 Research karo",
    "chat.wake": "Hey Nixie", "chat.wakeOn": "Wake word sun rahi hun — bolo 'Hey Nixie'", "chat.wakeOff": "Wake word band",
    "agents.sub": "Har agent detail me — model badlo, on/off karo, seedha baat karo, naye banao",
    "agents.new": "Naya Agent", "agents.chat": "Baat karo", "agents.details": "Details", "agents.tasks": "tasks",
    "agents.custom": "custom", "agents.delete": "Delete", "agents.save": "Save karo", "agents.cancel": "Cancel",
    "memory.add": "Memory jodo", "memory.ph": "jaise: mujhe chhote answers pasand hain",
    "memory.save": "Save karo", "memory.title": "Permanent memory", "memory.search": "Dhoondo…",
    "memory.sub": "Jo Nixie yaad rakhti hai — aur seekhti rehti hai",
    "memory.learning": "Learning log", "memory.session": "Current session (ye baat-cheet)",
    "memory.sessionEmpty": "Is session me abhi koi baat nahi hui — Nixie se kuch poochho!",
    "memory.clearSession": "Session saaf karo",
    "req.sub": "Crew ka har kaam — kisi ek pe click karo, poori kahani dekho",
    "req.all": "Sab", "req.open": "Kholo",
    "prov.sub": "Koi bhi API — Groq, OpenAI, OpenRouter, Ollama… jo bhi OpenAI-compatible ho",
    "prov.add": "Provider jodo", "prov.test": "Test", "prov.fetch": "Models lao", "prov.remove": "Hatao",
    "tools.screen": "Screen", "tools.capture": "Capture karo", "tools.screenq": "Screen ke baare me kuch poochho…",
    "tools.ask": "Poochho", "tools.media": "Media Lab", "tools.mediasub": "Audio → text • Video → samajh • Image → vivaran",
    "tools.files": "Files", "tools.sub": "Sab kuch jo agents use kar sakte hain — screen, media, files",
    "set.general": "General", "set.lang": "Bhasha", "set.reflect": "Task ke baad auto-seekho",
    "set.health": "System sehat", "set.drun": "Chalao", "set.ddeep": "Deep", "set.dfix": "Theek karo",
    "set.preset": "Performance preset",
    "set.shell": "Shell mode", "set.routing": "Task routing", "set.headless": "Browser headless", "set.voice": "Awaaz",
    "set.tts": "Jawab bolo", "set.voicev": "Voice", "set.test": "🔊 Test",
    "set.models": "Model routing", "set.budget": "Token budget / task", "set.budgetHint": "Ek task me itne tokens ke baad Nixie rok degi (0 = no limit)", "set.data": "Data", "set.export": "Memory JSON export",
    "set.integrations": "Integrations",
    "nav.usage": "Usage", "usage.sub": "Roz / model / agent ke hisaab se token kharch",
    "usage.daily": "Rozana tokens",
    "feed.task": "naya task", "feed.done": "poora", "feed.tool": "tool", "feed.learn": "seekha",
    "status.thinking": "soch rahi", "status.working": "kaam kar rahi", "status.idle": "aaram",
  },
};

let lang = safeStorage.get("nixie-lang") || "en";

export function t(key) {
  return (STRINGS[lang] && STRINGS[lang][key]) || STRINGS.en[key] || key;
}
export function getLang() {
  return lang;
}
export function setLang(l) {
  lang = l === "hi" ? "hi" : "en";
  safeStorage.set("nixie-lang", lang);
  applyI18n();
}
export function applyI18n() {
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-ph]").forEach((el) => {
    el.placeholder = t(el.dataset.i18nPh);
  });
}
