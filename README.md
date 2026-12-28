# ◕ ◕ NIXIE

**A cute multi-agent OS for your laptop.**
Voice (wake word!) • Video • Screen • Browser • Files • Memory • Telegram • Notion — ek hi dashboard me, live, aur ab ek **desktop app** bhi.

`nixie` = nixie tube (retro-tech glowing display) + paani ki pari (cute water fairy) 🧚

![python](https://img.shields.io/badge/python-3.10%2B-blue) ![platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows%20%7C%20macOS-green) ![license](https://img.shields.io/badge/license-Apache--2.0-orange) ![version](https://img.shields.io/badge/version-0.1.0-pink)

---

## ✨ Ye kya hai?

Nixie tumhare laptop pe chalne wala ek **multi-agent system** hai:

- 🧚 **Manager** tumse baat karta hai, kaam samajhta hai, aur specialist agents ko deta hai
- 🧑‍💻 **Coder** code likhta hai, **chala** kar dikhaata hai, debug karta hai
- ✍️ **Writer** content likhta hai • 🕸️ **Scraper** web se data nikaalta hai (apne browser ke saath)
- 🔍 **Researcher** multi-source research • 📊 **Analyst** data analysis + charts • 🌐 **Translator** translation
- 🧭 **Planner** complex tasks ko chhote steps me todta hai aur independent steps **parallel** me chala deta hai — fast + token-safe
- Manager ke paas **voice** (sunno + bolo), **video samajh**, **screen dekhne**, aur **YouTube download** ki power hai
- **Hey Nixie** bolo — kahi se bhi wake ho jaati hai (voice wake word)
- Sab **yaad** rakhte hain — jitna use karoge, Nixie utni tumhare hisaab se smart hoti jayegi
- **Telegram** se updates + chat • **Notion** padh + likh sakti hai
- Dashboard me **live graph** dikhta hai: kaunsa agent kya kar raha hai, kaunse tools chal rahe hain

```
                        ┌─────────────┐
                        │  🧚 MANAGER │  ← voice • video • screen • delegation
                        └──────┬──────┘
        ┌──────────┬───────────┼───────────┬──────────┬─────────┐
        ▼          ▼           ▼           ▼          ▼         ▼
   ┌────────┐ ┌────────┐ ┌─────────┐ ┌──────────┐ ┌───────┐ ┌──────┐
   │ CODER  │ │ WRITER │ │ SCRAPER │ │RESEARCHER│ │ANALYST│ │TRANS.│
   └───┬────┘ └───┬────┘ └────┬────┘ └────┬─────┘ └───┬───┘ └──┬───┘
       │          │           │           │           │        │
   shell+fs    web+fs     browser+scrape  search     pandas   fs+llm
                                          +scrape    +charts  +notion
```

**Koi bhi API kaam karta hai** — Groq (default, free), OpenAI, OpenRouter, Together, Mistral, DeepSeek, ya tumhara khud ka Ollama/LM Studio/vLLM. Dashboard se 30 second me add karo.

---

## 🚀 Install

### Linux (Ubuntu/Debian/Fedora/Arch) & macOS

```bash
git clone https://github.com/Abhijeetb0/nixie.git
cd nixie
bash install.sh
```

Bas. Installer sab karega — Python venv, dependencies, Chromium browser, `.env`, health check, aur **desktop shortcut bhi (Nixie icon ke saath)** — Linux me applications menu, macOS me ~/Applications. Phir:

```bash
bash run.sh              # Nixie desktop app window (icon se bhi khulega)
# ya
source .venv/bin/activate
nixie app                # desktop app window
nixie start              # browser me dashboard
```

### Windows

1. [Python 3.10+](https://www.python.org/downloads/) install karo — **"Add python.exe to PATH"** zaroor check karna
2. Repo clone/download karo, folder me jao
3. **`install.bat`** double-click karo — Desktop + Start Menu pe **Nixie icon** aa jayega
4. Desktop ke **Nixie** icon se start karo (ya `run.bat`)

### Manual (koi bhi OS)

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
playwright install chromium
cp .env.example .env             # Windows: copy .env.example .env
# .env me apni GROQ_API_KEY daalo
nixie app                        # desktop app | nixie start = browser
```

> **API key kahan se?** Free Groq key: [console.groq.com/keys](https://console.groq.com/keys) — 1 minute ka kaam. Koi bhi OpenAI-compatible provider chalega (neeche dekho).

---

## 🖥 Desktop app + 🎤 Voice wake

- `nixie app` ek **real app window** kholta hai (pywebview — apna icon, browser ki zaroorat nahi). Install hone pe shortcut mil jata hai: Linux `.desktop`, macOS `.app`, Windows `.lnk` — sab Nixie icon ke saath.
- Window me **"Hey Nixie"** button ON karo — phir bas bolo:
  - **"Hey Nixie"** / **"Hello Nixie"** → Nixie jag jaati hai 🎧
  - apna kaam bolo → crew chalti hai → **jawab awaaz me** aata hai (Neerja — Indian English)
  - follow-up bhi poochho — conversation chalti rehti hai (current session memory)
  - "so jao" / "sleep" → Nixie wapas wake-word mode me
- Voice baat-cheet **current memory** me rehti hai — context kabhi nahi tootta. Memory tab me "Current session" me poori conversation dekh sakte ho.

---

## 🎛 Dashboard

| Tab | Kya hai |
|---|---|
| **Dashboard** | Live agent graph — kaun busy hai, kaunsa tool chal raha hai, activity feed, stats (server uptime) |
| **Chat** | Crew se baat — type karo, 🎙 bolo, 📎 audio/video/image attach karo. Jawab VOICE me bhi. Wake word toggle yahin hai |
| **Agents** | Har agent ka card — model badlo, on/off karo, **asli system prompt dekho/edit karo**, direct usi se chat karo, **naye custom agents banao** |
| **Requests** | Har request ki poori kahani — kis agent ne kaunse tools use kiye, final reply, timeline. Agent-wise filter bhi |
| **Memory** | Long-term memory + **current session** + learning log — search, add, delete |
| **Providers** | Koi bhi API add karo (name + base URL + key + models), Test button se check karo |
| **Tools** | Screen capture + "screen ke baare me poochho", Media Lab (audio/video/image), File browser (parent navigation ke saath) |
| **Settings** | Language (English⇄Hinglish), voice, wake word, shell safety, task routing (auto/planned/direct), model routing, **Integrations (Telegram + Notion)** |

**Language toggle**: sidebar me `EN ⇄ हिं` — pura dashboard Hinglish me ho jata hai. Aur Nixie khud tumhari bhasha mirror karti hai — **English, Hindi, Hinglish** jo tum use karo.

---

## ✈️ Telegram setup

Nixie ko Telegram pe le jao — updates + chat, kahin se bhi:

1. Telegram me **@BotFather** kholo → `/newbot` → naam + username do → **bot token** milega
2. Dashboard → **Settings → Integrations → Telegram** → token paste karo → Save (token turant verify hota hai)
3. Apne phone se apne bot ko **/start** bhejo
4. Wapas dashboard me chat **approve** karo (pending chats me dikhega)
5. Done! Ab:
   - Nixie **task updates** Telegram pe bhejegi — 🆕 task shuru, ✅ task done
   - Wahan **chat** bhi kar sakte ho — "research karo...", "meri laptop ki battery batao" — English/Hindi/Hinglish sab chalega
   - Chats kabhi bhi dashboard se **revoke** kar sakte ho

## 📓 Notion setup

Nixie ko tumhara Notion padhna + likhna sikhao:

1. [notion.so/my-integrations](https://www.notion.so/my-integrations) → new integration → **internal token** copy karo
2. Notion me jo pages chahiye unhe integration se connect karo (page `⋯` menu → **Connections** → apna integration)
3. Dashboard → **Settings → Integrations → Notion** → token paste karo
4. Bas! Ab bolo: *"mera Notion search karo 'project plan'"* ya *"is page me notes jodo"* — researcher agent `notion_search` / `notion_read` / `notion_write` use karega

---

## 🎙 Voice • 🎬 Video • 🖥 Screen

- **Bolo**: Chat me 🎙 dabao → bolo → stop. Ya wake word ON karke "Hey Nixie" bolo. Tumhari awaaz text ban kar crew ko jaati hai (Groq Whisper).
- **Sunno**: Har reply voice me bol sakti hai (Neerja — Indian English female; settings me badal sakte ho).
- **Video**: Chat me video attach karo, ya Tools → Media Lab — keyframes + audio dono se samajh kar batati hai. YouTube link bhejo to `yt-dlp` se download kar deti hai (~/Downloads/nixie).
- **Screen**: *"Mere screen pe right-upar kya dikh raha hai?"* — Nixie screenshot leti hai, upar **A1–H6 grid** overlay daalti hai (columns A–H, rows 1–6), aur vision model se exact location batati hai ("button C4 me hai, top-right corner").

---

## 🧠 Memory & Learning

Nixie har task se seekhti hai:

- **"Yaad rakhna ki…"** / **"Remember that…"** — turant permanent memory me save (prefix saaf hokar sirf baat save hoti hai, "yaad rakhna ki" nahi)
- **Current session** — is baat-cheet ka context hamesha sath rehta hai (voice loop me bhi)
- Har task ke baad chhota **reflection** step — kya new cheez pata chali tumhare baare me? (preferences, facts, skills)
- 👍👎 ratings aur comments bhi memory me jaate hain
- Har agent ke system prompt me **"What Nixie remembers about the user"** block inject hota hai
- Sab kuch local hai: `~/.nixie/data/nixie.db` (SQLite) — kahin upload nahi hota

---

## 🔌 Koi bhi API add karo

Dashboard → **Providers** → `+ Add Provider`:

| Field | Example |
|---|---|
| Name | `myapi` |
| Base URL | `https://api.example.com/v1` |
| API key | `sk-...` ya `env:MY_API_KEY` |
| Models | `model-a, model-b` |

Jo bhi OpenAI-compatible ho chalega — Groq, OpenAI, OpenRouter, Together, Mistral, DeepSeek, Fireworks, Ollama (`http://localhost:11434/v1`), LM Studio, vLLM… Builtin templates pehle se maujood hain (capability tags ke saath — chat / tools / vision / stt / reasoning / fast). **⇩ Fetch** dabao to live model list `~/.nixie/cache/models.json` me cache ho jaati hai — wahi dropdowns me dikhti hain.

**Model routing** (Settings → Model routing): har agent + vision/STT/reflection binding ka apna **fallback chain** — primary fail ho to Nixie automatically next model pe switch karti hai (dashboard me 🔀 dikhta hai), aur 429/rate-limit pe provider thodi der cool-down me chala jaata hai. Har task ka **token budget** bhi set kar sakte ho (default 1,50,000) — uske baad Nixi task rok deti hai.

**Key sirf tumhare laptop pe** save hoti hai (`~/.nixie/providers.json`, chmod 600 + `.env`) — repo me kabhi commit nahi hoti, aur API se kabhi return nahi hoti (sirf masked preview — `gsk_…Xf3q`).

Chat me hi poochho: *"kaunsa model chal raha hai?"* ya *"coder ke liye gpt-oss-120b laga do"* — Manager khud `list_available_models` / `test_model` / `switch_agent_model` use karega (session ya permanent).

---

## 🤖 Custom agents

Agents tab → `+ New Agent` → naam, emoji, prompt, tools, model — done. Naya agent turant manager ki crew me aa jata hai aur delegate ho sakta hai. Custom agents ka prompt dashboard se **dekh aur edit** kar sakte ho.

---

## 🛡 Security

- **Local-first**: default `127.0.0.1` pe bind hota hai. DNS-rebinding attack (evil host → 127.0.0.1) Host-header check se block hota hai.
- **Token auth**: `nixie start --host 0.0.0.0` karo to dashboard sirf `?token=...` wale link se khulta hai (token `~/.nixie/.token` me, server start pe print hota hai).
- **Secret files HTTP se kabhi nahi jaate**: `.env`, SSH keys, `*.pem`, cloud credentials — `/api/fs/*` inhe serve karne se mana karta hai (path normalize karke check hota hai — `../` tricks aur symlinks bhi block). (Agents tumhare bolo pe sab padh sakte hain — ye sirf raw HTTP API ka guard hai.)
- **Shell safety**: default `Full auto` — lekin catastrophic commands **hamesha** block:
  - `rm -rf /`, `rm -rf /*`, `rm -rf /home`, `sudo rm -rf /`, `/bin/rm -rf /`
  - `cd / && rm -rf /`, `echo hi; sudo rm -rf /` (har sub-command check hota hai)
  - `bash -c "rm -rf /"` (quotes ke andar bhi)
  - `curl ... | sh` / `wget ... | sh`
  - shutdown/reboot, mkfs, fork bombs, dd of=/dev/…
  - Timeout pe **poora process tree** kill hota hai (sirf wrapper nahi — no zombies)
- `Smart gate` mode me risky commands (rm, pip install, sudo…) pe dashboard me Approve/Deny popup aata hai.
- API keys local files me, git-ignored, API responses se redacted.
- Screen/file access ke liye agents ko sirf tumhare bolo pe chalna — sab activity feed me log hota hai.

---

## 💻 CLI

```bash
nixie app                # desktop app window (pywebview + icon)
nixie app --port 9000    # custom port
nixie start              # dashboard server (browser auto-open)
nixie start --no-browser # browser mat kholo
nixie start --host 0.0.0.0  # LAN access — token link print hoga
nixie chat               # terminal me crew se baat (rich formatting)
nixie chat --agent coder # seedha coder se
nixie doctor            # health check — deps, keys, API ping, server import, DB writability
nixie agents             # agent list
nixie config             # providers + settings summary
```

---

## 🧰 Project structure

```
nixie/
├── nixie/
│   ├── core/
│   │   ├── agent.py          # BaseAgent — LLM+tools+memory loop
│   │   ├── orchestrator.py   # task pipeline + delegation + session memory
│   │   ├── approvals.py      # shell approval flow
│   │   ├── eventbus.py       # live events → dashboard
│   │   ├── config.py         # paths, settings, provider templates
│   │   ├── integrations.py   # Telegram/Notion config store (local)
│   │   ├── llm/              # OpenAI-compatible provider layer
│   │   └── memory/           # SQLite store + learner (FTS5 search)
│   ├── tools/                # 30+ tools: fs, shell, screen, browser,
│   │                         # scrape, media (STT/TTS/video), notion, system…
│   ├── agents/               # 8 built-in agents (planner included) + custom registry
│   ├── server/
│   │   ├── app.py            # FastAPI + security middleware + lifespan
│   │   ├── api.py            # REST routes (auth, validation, guards)
│   │   ├── telegram.py       # Telegram bridge (long-polling, updates)
│   │   └── static/           # dashboard (vanilla JS, wake word included)
│   ├── assets/icons/         # app icons — optional, generated locally (see its README)
│   └── cli.py                # nixie command (app | start | chat | doctor…)
├── tests/                    # pytest suite (59 tests incl. security; pip install -e ".[dev]")
├── install.sh / install.bat  # installers + desktop shortcuts
└── run.sh / run.bat          # quick start (desktop app)
```

---

## 🩺 Troubleshooting

| Problem | Fix |
|---|---|
| `python3-venv` error (Ubuntu) | `sudo apt install python3-venv` |
| Browser tools fail | `playwright install chromium` chalao |
| Voice transcribe fail (video) | ffmpeg install karo: `sudo apt install ffmpeg` |
| Desktop app nahi khulta (Linux) | `sudo apt install libwebkit2gtk-4.1-dev` phir `pip install pywebview` |
| Wake word nahi sunta | Chrome/Edge ya Nixie app use karo + mic permission allow karo |
| "No provider available" | `.env` me `GROQ_API_KEY=...` daalo, ya Ollama start karo |
| Windows me python nahi mila | Python installer me "Add to PATH" check karo |
| Telegram update nahi aa raha | Bot token sahi? Chat approved? Internet? |
| `nixie doctor` sab check karta hai — sabse pehle wahi chalao | |

---

## 🗺 Roadmap

- [ ] Streaming replies (token-by-token)
- [ ] Scheduled tasks (cron-style)
- [ ] Local embeddings for semantic memory
- [ ] Plugin system for third-party tools
- [ ] WhatsApp bridge

---

## 📄 License

Apache-2.0 — see [LICENSE](LICENSE).

Banaya gaya ❤️ (aur bahut saare ☕) ke saath — **Nixie** 🧚
