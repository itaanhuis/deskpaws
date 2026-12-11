#!/usr/bin/env bash
# DeskPaws setup for Linux and macOS.
#
#   ./scripts/setup.sh [--optional] [--system-deps] [--no-models] [--no-voice] [--no-build]
#
#   --optional     also install optional Python extras (openWakeWord, Porcupine, Kokoro,
#                  OpenCV webcam, active-window tracking, WebRTC VAD)
#   --system-deps  install PortAudio etc. with the system package manager (asks for sudo)
#   --no-models    do not pull the default Ollama models
#   --no-voice     skip downloading the offline voice files
#   --no-build     skip npm install / build
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
VENV="$BACKEND/.venv"
OPTIONAL=0 SYSDEPS=0 MODELS=1 VOICE=1 BUILD=1
for arg in "$@"; do
  case "$arg" in
    --optional) OPTIONAL=1 ;;
    --system-deps) SYSDEPS=1 ;;
    --no-models) MODELS=0 ;;
    --no-voice) VOICE=0 ;;
    --no-build) BUILD=0 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg"; exit 2 ;;
  esac
done

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✔\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '  \033[31m✘\033[0m %s\n' "$*"; exit 1; }

OS="$(uname -s)"

# ----------------------------------------------------------------- system deps
bold "1/5  System packages"
if [[ "$OS" == "Linux" ]]; then
  PKGS_APT="python3-venv python3-dev libportaudio2 libasound2-dev xdotool wmctrl"
  PKGS_DNF="python3-devel portaudio alsa-lib-devel xdotool wmctrl"
  PKGS_PAC="python portaudio alsa-lib xdotool wmctrl"
  if [[ $SYSDEPS == 1 ]]; then
    if command -v apt-get >/dev/null; then sudo apt-get update && sudo apt-get install -y $PKGS_APT
    elif command -v dnf >/dev/null; then sudo dnf install -y $PKGS_DNF
    elif command -v pacman >/dev/null; then sudo pacman -S --needed --noconfirm $PKGS_PAC
    elif command -v zypper >/dev/null; then sudo zypper install -y python3-devel portaudio alsa-devel xdotool wmctrl
    else warn "Unknown package manager – install PortAudio (libportaudio2) yourself."; fi
  else
    if ! ldconfig -p 2>/dev/null | grep -q libportaudio; then
      warn "PortAudio not found (needed for the microphone). Re-run with --system-deps or install:"
      warn "  Debian/Ubuntu: sudo apt install $PKGS_APT"
      warn "  Fedora:        sudo dnf install $PKGS_DNF"
      warn "  Arch:          sudo pacman -S $PKGS_PAC"
    else ok "PortAudio found"; fi
  fi
  if [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]]; then
    warn "Wayland session: the overlay runs through XWayland; screen capture uses grim/gnome-screenshot/spectacle"
    warn "or the desktop portal, and walking on other windows is not available (Wayland hides window positions)."
  fi
elif [[ "$OS" == "Darwin" ]]; then
  xcode-select -p >/dev/null 2>&1 || warn "Xcode command line tools missing: run  xcode-select --install"
  if [[ $SYSDEPS == 1 ]] && command -v brew >/dev/null; then brew install portaudio || true; fi
  ok "macOS: grant Microphone, Screen Recording and Accessibility to DeskPaws when asked"
fi

# ---------------------------------------------------------------------- python
bold "2/5  Python backend"
PY=""
for cand in python3.12 python3.11 python3.13 python3.10 python3; do
  if command -v "$cand" >/dev/null; then
    if "$cand" -c 'import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)'; then PY="$cand"; break; fi
  fi
done
[[ -n "$PY" ]] || die "Python 3.10 – 3.13 is required (python.org, brew install python@3.12, or your package manager)."
ok "Using $($PY --version) ($PY)"
if [[ ! -x "$VENV/bin/python" ]]; then
  "$PY" -m venv "$VENV" || die "Could not create a virtualenv (Debian/Ubuntu: sudo apt install python3-venv)"
fi
"$VENV/bin/python" -m pip install --upgrade pip wheel >/dev/null
"$VENV/bin/python" -m pip install -r "$BACKEND/requirements.txt"
if [[ $OPTIONAL == 1 ]]; then
  "$VENV/bin/python" -m pip install -r "$BACKEND/requirements-optional.txt" || warn "Some optional packages failed to install (the app works without them)"
fi
(cd "$BACKEND" && "$VENV/bin/python" -c "import companion, uvicorn") || die "Backend import check failed"
ok "Backend environment ready: $VENV"

# ----------------------------------------------------------------------- voice
bold "3/5  Offline voice files (wake word, speech recognition, Adam & Eva voices)"
if [[ $VOICE == 1 ]]; then
  (cd "$BACKEND" && "$VENV/bin/python" -m companion.voice.assets --defaults) \
    || warn "Voice download failed – you can retry later in the app (Setup tab)."
else
  warn "Skipped (--no-voice). Download later from the Setup tab."
fi

# ---------------------------------------------------------------------- ollama
bold "4/5  Ollama + default models"
if command -v ollama >/dev/null; then
  ok "Ollama $(ollama --version 2>/dev/null | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -1) installed"
  if ! curl -fsS http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
    warn "Ollama is not running – starting 'ollama serve' in the background"
    (nohup ollama serve >/dev/null 2>&1 &) ; sleep 3
  fi
  if [[ $MODELS == 1 ]]; then
    for m in qwen2.5:3b qwen3-vl:2b; do
      if ollama list 2>/dev/null | awk '{print $1}' | grep -qx "$m"; then ok "$m already present"
      else echo "  pulling $m …"; ollama pull "$m" || warn "Pull of $m failed – retry from the app's Setup tab"; fi
    done
  fi
else
  warn "Ollama is not installed."
  if [[ "$OS" == "Darwin" ]]; then warn "  Install: https://ollama.com/download  (or: brew install ollama)"
  else warn "  Install: https://ollama.com/download/linux  (official script: curl -fsSL https://ollama.com/install.sh | sh)"; fi
  warn "  The app's Setup tab will pull the default models (qwen2.5:3b, qwen3-vl:2b) with one click."
fi

# ---------------------------------------------------------------------- desktop
bold "5/5  Desktop app (Electron + React)"
if [[ $BUILD == 1 ]]; then
  command -v npm >/dev/null || die "Node.js 20+ with npm is required (https://nodejs.org)"
  NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
  [[ "$NODE_MAJOR" -ge 20 ]] || die "Node.js 20+ is required (found $(node --version))"
  cd "$ROOT"
  if [[ -f package-lock.json ]]; then npm ci; else npm install; fi
  npm run build
  ok "Built"
fi

bold "Done!"
echo "  Start DeskPaws:        npm start"
echo "  Development mode:      npm run dev"
echo "  Installer for this OS: npm run dist"
