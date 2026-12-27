# ◕ ◕ NIXIE

**A cute multi-agent OS for your laptop.**
Voice • Video • Screen • Browser • Files • Memory — ek hi dashboard me, live.

`nixie` = nixie tube (retro-tech glowing display) + paani ki pari (cute water fairy) 🧚

![python](https://img.shields.io/badge/python-3.10%2B-blue) ![platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows%20%7C%20macOS-green) ![license](https://img.shields.io/badge/license-Apache--2.0-orange) ![version](https://img.shields.io/badge/version-0.1.0-pink)

---

## ✨ Ye kya hai?

Nixie tumhare laptop pe chalne wala ek **multi-agent system** hai:

- 🧚 **Manager** tumse baat karta hai, kaam samajhta hai, aur specialist agents ko deta hai
- 🧑‍💻 **Coder** code likhta hai, **chala** kar dikhaata hai, debug karta hai
- ✍️ **Writer** content likhta hai • 🕸️ **Scraper** web se data nikaalta hai (apne browser ke saath)
- 🔍 **Researcher** multi-source research • 📊 **Analyst** data analysis + charts • 🌐 **Translator** translation
- Manager ke paas **voice** (suno + bolo), **video samajh**, aur **screen dekhne** ki power hai
- Sab **yaad** rakhte hain — jitna use karoge, Nixie utni tumhare hisaab se smart hoti jayegi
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
                                          +scrape    +charts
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

Bas. Installer sab karega — Python venv, dependencies, Chromium browser, `.env`, aur health check. Phir:

```bash
bash run.sh        # dashboard khulega: http://127.0.0.1:8317
```

### Windows

1. [Python 3.10+](https://www.python.org/downloads/) install karo — **"Add python.exe to PATH"** zaroor check karna
2. Repo clone/download karo, folder me jao
3. **`install.bat`** double-click karo
4. Install hone ke baad **`run.bat`** double-click karo

### Manual (koi bhi OS)

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
playwright install chromium
cp .env.example .env             # Windows: copy .env.example .env
# .env me apni GROQ_API_KEY daalo
nixie start
```

> **API key kahan se?** Free Groq key: [console.groq.com/keys](https://console.groq.com/keys) — 1 minute ka kaam. Koi bhi OpenAI-compatible provider chalega (neeche dekho).

---

## 🎛 Dashboard

`nixie start` karne pe browser me dashboard khulta hai (`http://127.0.0.1:8317`):

| Tab | Kya hai |
|---|---|
| **Dashboard** | Live agent graph — kaun busy hai, kaunsa tool chal raha hai, activity feed, stats |
| **Chat** | Crew se baat — type karo, 🎙 bolo, ya 📎 audio/video/image attach karo. Jawab VOICE me bhi aata hai |
| **Agents** | Har agent ka card — model badlo, on/off karo, direct usi se chat karo, **naye custom agents banao** |
| **Memory** | Jo Nixie yaad rakhti hai — search, add, delete, learning log |
| **Providers** | Koi bhi API add karo (name + base URL + key + models), Test button se check karo |
| **Tools** | Screen capture + "screen ke baare me poochho", Media Lab (audio/video/image), File browser |
| **Settings** | Language (English⇄Hinglish), voice, shell safety, model routing |

**Language toggle**: sidebar me `EN ⇄ हिं` — pura dashboard Hinglish me ho jata hai.

---

## 🎙 Voice • 🎬 Video • 🖥 Screen

- **Bolo**: Chat tab me 🎙 dabao → bolo → dobara dabao. Tumhari awaaz text ban kar Nixie ko jaati hai (Groq Whisper).
- **Sunno**: Har reply voice me bola jata hai (Neerja — Indian English female; settings me badal sakte ho).
- **Video**: Chat me video attach karo, ya Tools → Media Lab me analyze karo — keyframes + audio dono se samajh kar batati hai. YouTube link download karna ho to bolo (`yt-dlp` se).
- **Screen**: *"Mere screen pe right-upar kya dikh raha hai?"* — Nixie screenshot leti hai, uske upar **A1–H8 grid** overlay daalti hai, aur vision model se exact location batati hai ("button C4 me hai, top-right corner"). Tools tab me live capture + question bhi kar sakte ho.

---

## 🧠 Memory & Learning

Nixie har task se seekhti hai:

- **"Yaad rakhna ki…"** — turant permanent memory me save
- Har task ke baad ek chhota **reflection** step — kya new cheez pata chali tumhare baare me? (preferences, facts, skills)
- 👍👎 ratings aur comments bhi memory me jaate hain
- Har agent ka system prompt me **"What Nixie remembers about the user"** block inject hota hai — aur jitna zyada use, utni relevant memories upar aati hain (importance + recency + hits)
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

Jo bhi OpenAI-compatible ho, chalega — Groq, OpenAI, OpenRouter, Together, Mistral, DeepSeek, Fireworks, Ollama (`http://localhost:11434/v1`), LM Studio, vLLM… Builtin templates pehle se maujood hain. Phir **Agents** tab me har agent ka model badal do (ya Settings → Model routing).

**Key sirf tumhare laptop pe** save hoti hai (`~/.nixie/providers.json` + `.env`) — repo me kabhi commit nahi hoti.

---

## 🤖 Custom agents

Agents tab → `+ New Agent` → naam, emoji, prompt, tools, model — done. Naya agent turant manager ki crew me aa jata hai aur delegate ho sakta hai. (Custom agents edit/delete bhi ho sakte hain.)

---

## 🛡 Security

- Server sirf `127.0.0.1` pe bind hota hai (localhost only). Network pe expose mat karo bina soche — koi auth nahi hai.
- **Shell safety** (Settings me): default `Full auto` — lekin catastrophic commands (disk wipe, `rm -rf /`, shutdown, fork bombs) **hamesha block** hain. `Smart gate` mode me risky commands (rm, pip install, sudo…) pe dashboard me Approve/Deny popup aata hai.
- API keys local files me, git-ignored.
- Screen/file access ke liye agents ko sirf tumhare bolo pe chalna — sab activity feed me log hota hai.

---

## 💻 CLI

```bash
nixie start              # dashboard server (browser auto-open)
nixie start --port 9000  # custom port
nixie start --no-browser # browser mat kholo
nixie chat               # terminal me crew se baat (rich formatting)
nixie chat --agent coder # seedha coder se
nixie doctor             # health check — deps, keys, API ping, browser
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
│   │   ├── orchestrator.py   # task pipeline + delegation
│   │   ├── approvals.py      # shell approval flow
│   │   ├── eventbus.py       # live events → dashboard
│   │   ├── config.py         # paths, settings, provider templates
│   │   ├── llm/              # OpenAI-compatible provider layer
│   │   └── memory/           # SQLite store + learner (FTS5 search)
│   ├── tools/                # 29 tools: fs, shell, screen, browser,
│   │                         # scrape, media (STT/TTS/video), system…
│   ├── agents/               # 7 built-in agents + custom registry
│   ├── server/               # FastAPI + WebSocket + static dashboard
│   └── cli.py                # nixie command
├── tests/                    # pytest suite
├── install.sh / install.bat  # installers
└── run.sh / run.bat          # quick start
```

---

## 🩺 Troubleshooting

| Problem | Fix |
|---|---|
| `python3-venv` error (Ubuntu) | `sudo apt install python3-venv` |
| Browser tools fail | `playwright install chromium` chalao |
| Voice transcribe fail (video) | ffmpeg install karo: `sudo apt install ffmpeg` |
| "No API provider with a key" | `.env` me `GROQ_API_KEY=...` daalo, server restart |
| Windows me python nahi mila | Python installer me "Add to PATH" check karo |
| Search 0 results | Internet/region issue — agents browser-search fallback use karte hain |
| `nixie doctor` sab check karta hai — sabse pehle wahi chalao | |

---

## 🗺 Roadmap

- [ ] Streaming replies (token-by-token)
- [ ] Scheduled tasks (cron-style)
- [ ] Local embeddings for semantic memory
- [ ] Plugin system for third-party tools
- [ ] Telegram/WhatsApp bridge

---

## 📄 License

Apache-2.0 — see [LICENSE](LICENSE).

Banaya gaya ❤️ (aur bahut saare ☕) ke saath — **Nixie** 🧚
