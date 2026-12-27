#!/usr/bin/env bash
# ════════════════════════════════════════════════════════════
#  Nixie installer — Linux / macOS
#  Usage:  bash install.sh
# ════════════════════════════════════════════════════════════
set -e

BOLD='\033[1m'; CYAN='\033[36m'; GREEN='\033[32m'; YELLOW='\033[33m'; RED='\033[31m'; NC='\033[0m'

echo -e "${CYAN}"
echo "  ╭─────────────────────────────────────╮"
echo "  │  ◕   ◕   NIXIE  installer   ◕   ◕  │"
echo "  ╰──┬╱╲┬───────────────────────────────╯"
echo -e "${NC}"

need() { command -v "$1" >/dev/null 2>&1; }

# ── 1. python check ─────────────────────────────────────────
if ! need python3; then
    echo -e "${RED}✗ python3 nahi mila.${NC}"
    echo "  Ubuntu/Debian : sudo apt install python3 python3-venv python3-pip"
    echo "  Fedora        : sudo dnf install python3 python3-pip"
    echo "  Arch          : sudo pacman -S python python-pip"
    exit 1
fi

PYV=$(python3 -c 'import sys; print(f"{sys.version_info[0]}{sys.version_info[1]}")')
if [ "$PYV" -lt 310 ]; then
    echo -e "${RED}✗ Python 3.10+ chahiye (mila: $(python3 --version))${NC}"
    exit 1
fi
echo -e "${GREEN}✓${NC} $(python3 --version)"

# ── 2. venv + deps ──────────────────────────────────────────
if [ ! -d .venv ]; then
    echo -e "${CYAN}→ virtual environment bana raha hun…${NC}"
    if ! python3 -m venv .venv 2>/dev/null; then
        echo -e "${YELLOW}⚠ venv fail hua — python3-venv install karo:${NC}"
        echo "  sudo apt install python3-venv   (Debian/Ubuntu)"
        exit 1
    fi
fi
# shellcheck disable=SC1091
source .venv/bin/activate
echo -e "${CYAN}→ dependencies install ho rahi hain (ek-do minute)…${NC}"
pip install --upgrade pip wheel --quiet
pip install -r requirements.txt --quiet
pip install -e . --quiet
echo -e "${GREEN}✓ dependencies ready${NC}"

# ── 3. chromium (Nixie ka apna browser) ────────────────────
echo -e "${CYAN}→ Chromium browser download ho raha hai…${NC}"
python -m playwright install chromium
echo -e "${GREEN}✓ browser ready${NC}"

# ── 4. .env + API key ───────────────────────────────────────
if [ ! -f .env ]; then
    cp .env.example .env
    echo -e "${GREEN}✓${NC} .env banaya (examples se)"
fi
if ! grep -q "^GROQ_API_KEY=..*" .env; then
    echo ""
    echo -e "${BOLD}Groq API key daalo${NC} (free — console.groq.com/keys)"
    read -rp "  key paste karo (Enter = skip, baad me .env me bhi daal sakte ho): " APIKEY
    if [ -n "$APIKEY" ]; then
        # replace the empty GROQ_API_KEY= line
        sed -i "s|^GROQ_API_KEY=.*|GROQ_API_KEY=${APIKEY}|" .env
        echo -e "${GREEN}✓ key .env me save ho gayi${NC}"
    else
        echo -e "${YELLOW}⚠ baad me .env me GROQ_API_KEY=... daal dena${NC}"
    fi
fi

# ── 5. health check ──────────────────────────────────────────
echo ""
nixie doctor || true

echo ""
echo -e "${CYAN}═══════════════════════════════════════${NC}"
echo -e "${GREEN}✨ Nixie install ho gayi!${NC}"
echo ""
echo "  Start karne ke liye:"
echo -e "    ${BOLD}bash run.sh${NC}        (ya: source .venv/bin/activate && nixie start)"
echo ""
echo "  Terminal chat (dashboard ke bina):"
echo -e "    ${BOLD}source .venv/bin/activate && nixie chat${NC}"
echo ""
