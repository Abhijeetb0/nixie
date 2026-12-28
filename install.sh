#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════
#  Nixie installer — Linux / macOS
#  Usage:  bash install.sh
# ═══════════════════════════════════════════════════════════
set -e

BOLD='\033[1m'; CYAN='\033[36m'; GREEN='\033[32m'; YELLOW='\033[33m'; RED='\033[31m'; NC='\033[0m'

echo -e "${CYAN}"
echo "  ╭──────────────────────────────────────╮"
echo "  │  ◕   ◕   NIXIE  installer   ◕   ◕  │"
echo "  ╰──┬╱╲┬──────────────────────────────╯"
echo -e "${NC}"

need() { command -v "$1" >/dev/null 2>&1; }
REPO_DIR="$(cd "$(dirname "$0")" && pwd)"

# ── 0. outer-venv guard ─────────────────────────────────
# Nested venv confusion: .venv banane se pehle parent venv active ho to
# pip galat jagah install karta hai aur `command not found: nixie` milta hai.
if [ -n "$VIRTUAL_ENV" ]; then
    echo -e "${YELLOW}⚠ ek virtual environment already active hai:${NC} $VIRTUAL_ENV"
    echo "  pehle 'deactivate' karo, phir install.sh chalao (nested venv confusion)"
    read -rp "  phir bhi continue karein? [y/N] " -n 1 -r; echo
    case "$REPLY" in [yY]*) ;; *) echo "theek hai — deactivate karke wapas aana!"; exit 1 ;; esac
fi

# ── 1. python check ──────────────────────────────────────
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

# ── 2. venv + deps ─────────────────────────────────────────────
# Linux + system GTK: a plain venv HIDES the system's gi/Gtk/WebKit2 from
# pywebview (WebViewException: You must have either QT or GTK…). When the
# system python has them, the venv shares system site-packages so the
# desktop window engine keeps working.
VENV_FLAGS=""
if [ "$(uname)" = "Linux" ] && python3 -c "import gi; gi.require_version('WebKit2','4.1'); from gi.repository import Gtk, WebKit2" 2>/dev/null; then
    VENV_FLAGS="--system-site-packages"
    echo -e "${CYAN}→ system GTK + WebKit2 mila — venv usse share karega (desktop window ke liye)${NC}"
fi
if [ ! -d .venv ]; then
    echo -e "${CYAN}→ virtual environment bana raha hun…${NC}"
    if ! python3 -m venv $VENV_FLAGS .venv 2>/dev/null; then
        echo -e "${YELLOW}⚠ venv fail hua — python3-venv install karo:${NC}"
        echo "  sudo apt install python3-venv   (Debian/Ubuntu)"
        exit 1
    fi
elif [ -n "$VENV_FLAGS" ]; then
    echo -e "${YELLOW}ℹ purana .venv system GTK se share nahi karta${NC} — desktop window ke liye: rm -rf .venv && bash install.sh"
fi
# shellcheck disable=SC1091
source .venv/bin/activate
echo -e "${CYAN}→ dependencies install ho rahi hain (ek-do minute)…${NC}"
pip install --upgrade pip wheel --quiet
pip install -r requirements.txt --quiet
pip install -e . --quiet
echo -e "${GREEN}✓ dependencies ready${NC}"

# ── 2b. app icons (optional — repo ships without binaries, generate locally)
if [ ! -f "$REPO_DIR/nixie/assets/icons/nixie-icon.png" ]; then
    echo -e "${CYAN}→ app icon generate kar raha hun…${NC}"
    (cd "$REPO_DIR" && .venv/bin/python nixie/assets/icons/make_icons.py) \
        || echo -e "${YELLOW}⚠ icon skip — window default icon se chalega${NC}"
fi

# ── 3. chromium (Nixie ka apna browser) ─────────────────────
echo -e "${CYAN}→ Chromium browser download ho raha hai…${NC}"
python -m playwright install chromium
echo -e "${GREEN}✓ browser ready${NC}"

# ── 3b. desktop app engine (pywebview) ─────────────────────
if python -c "import webview" 2>/dev/null; then
    echo -e "${GREEN}✓ desktop app engine ready (pywebview)${NC}"
else
    echo -e "${YELLOW}⚠ pywebview import nahi hua — desktop window ke liye:${NC}"
    if [ "$(uname)" = "Linux" ]; then
        echo "  sudo apt install libwebkit2gtk-4.1-dev   (phir: pip install pywebview)"
    else
        echo "  pip install pywebview"
    fi
    echo "  (Nixie phir bhi browser me chalegi: nixie start)"
fi

# ── 4. .env + API key ───────────────────────────────────────
if [ ! -f .env ]; then
    cp .env.example .env
    echo -e "${GREEN}✓${NC} .env banaya (examples se)"
fi
if ! grep -q "^GROQ_API_KEY=..*" .env; then
    echo ""
    echo -e "${BOLD}Groq API key daalo${NC} (free — console.groq.com/keys)"
    # NOTE: quoted -r is safe; we do NOT use the key in a shell command
    read -rp "  key paste karo (Enter = skip, baad me .env me bhi daal sakte ho): " APIKEY
    if [ -n "$APIKEY" ]; then
        # python se update karo — sed -i BSD/GNU me alag behave karta hai, aur
        # key me | & \ jaise characters hote hi regex toot jata hai.
        APIKEY="$APIKEY" python3 - <<'PYEOF'
import os, pathlib
key = os.environ["APIKEY"].strip()
p = pathlib.Path(".env")
lines = p.read_text(encoding="utf-8").splitlines()
out, seen = [], False
for line in lines:
    if line.startswith("GROQ_API_KEY="):
        out.append(f"GROQ_API_KEY={key}")
        seen = True
    else:
        out.append(line)
if not seen:
    out.append(f"GROQ_API_KEY={key}")
p.write_text("\n".join(out) + "\n", encoding="utf-8")
PYEOF
        echo -e "${GREEN}✓ key .env me save ho gayi${NC}"
    else
        echo -e "${YELLOW}⚠ baad me .env me GROQ_API_KEY=... daal dena${NC}"
    fi
fi

# ── 5. desktop shortcut (app icon ke saath) ─────────────────
ICON="$REPO_DIR/nixie/assets/icons/nixie-icon.png"
if [ "$(uname)" = "Darwin" ]; then
    # macOS: ~/Applications me .app bundle
    APP="$HOME/Applications/Nixie.app"
    if [ -d "$APP" ]; then rm -rf "$APP"; fi
    mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
    cat > "$APP/Contents/MacOS/Nixie" <<MACOS
#!/usr/bin/env bash
cd "$REPO_DIR"
source .venv/bin/activate
exec python -m nixie app
MACOS
    chmod +x "$APP/Contents/MacOS/Nixie"
    if [ -f "$REPO_DIR/nixie/assets/icons/nixie-icon.icns" ]; then
        cp "$REPO_DIR/nixie/assets/icons/nixie-icon.icns" "$APP/Contents/Resources/AppIcon.icns"
    fi
    cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Nixie</string>
  <key>CFBundleDisplayName</key><string>Nixie</string>
  <key>CFBundleIdentifier</key><string>io.github.nixie.agentos</string>
  <key>CFBundleVersion</key><string>0.1.0</string>
  <key>CFBundleExecutable</key><string>Nixie</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
</dict>
</plist>
PLIST
    echo -e "${GREEN}✓ app icon install: ~/Applications/Nixie.app${NC}"
elif [ "$(uname)" = "Linux" ] && [ -d "$HOME/.local/share/applications" ]; then
    mkdir -p "$HOME/.local/share/applications"
    cat > "$HOME/.local/share/applications/nixie.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Nixie
Comment=Multi-agent OS for your laptop
Exec=$REPO_DIR/.venv/bin/python -m nixie app
Path=$REPO_DIR
Icon=$ICON
Terminal=false
Categories=Utility;System;
DESKTOP
    echo -e "${GREEN}✓ app icon install: applications menu me 'Nixie'${NC}"
fi

# ── 6. health check ─────────────────────────────────────
echo ""
nixie doctor || true

echo ""
echo -e "${CYAN}═══════════════════════════════════════════════${NC}"
echo -e "${GREEN}✨ Nixie install ho gayi!${NC}"
echo ""
echo "  Start karne ke liye:"
echo -e "    ${BOLD}bash run.sh${NC}          (desktop app window + icon)"
echo -e "    ${BOLD}nixie start${NC}          (browser me dashboard)"
echo ""
echo "  Terminal chat (dashboard ke bina):"
echo -e "    ${BOLD}source .venv/bin/activate && nixie chat${NC}"
echo ""
