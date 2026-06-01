#!/usr/bin/env bash
# ============================================================
# AI Photo Manager — Linux Installer
# ============================================================
# Installs AI Photo Manager to ~/.local/share/AiPhotoManager/ and
# creates a .desktop launcher so it appears in your app menu.
#
# Usage (from the project root):
#   chmod +x build/install_linux.sh
#   ./build/install_linux.sh
#
# Requirements:
#   • Python 3.10+ with venv support
#   • Internet connection (first run downloads pip packages)
# ============================================================

set -euo pipefail

APP_NAME="AI Photo Manager"
INSTALL_DIR="$HOME/.local/share/AiPhotoManager"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/256x256/apps"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

echo "============================================================"
echo "  AI Photo Manager — Linux Installer"
echo "============================================================"

# ── Find Python ────────────────────────────────────────────────
PYTHON=""
for py in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$py" &>/dev/null; then
        VER=$("$py" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
        MAJOR=$(echo "$VER" | cut -d. -f1)
        MINOR=$(echo "$VER" | cut -d. -f2)
        if [ "$MAJOR" -ge 3 ] && [ "$MINOR" -ge 10 ]; then
            PYTHON=$(command -v "$py")
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "[ERROR] Python 3.10+ not found."
    echo "  Ubuntu/Debian: sudo apt install python3.12 python3.12-venv"
    echo "  Fedora:        sudo dnf install python3.12"
    echo "  Arch:          sudo pacman -S python"
    exit 1
fi
echo "[OK] Using Python: $PYTHON ($VER)"

# ── Install application files ──────────────────────────────────
echo "[INFO] Installing to $INSTALL_DIR …"
mkdir -p "$INSTALL_DIR"

SRC_FILES=(
    app.py scanner.py extractors.py semantic.py database.py
    config.py app_logger.py backfill.py watcher.py launcher.py
    security.py auth_gate.py
    requirements.txt
)
for f in "${SRC_FILES[@]}"; do
    cp "$PROJECT_DIR/$f" "$INSTALL_DIR/"
done
cp -r "$PROJECT_DIR/.streamlit" "$INSTALL_DIR/"

# Copy icon if available
mkdir -p "$ICON_DIR"
if [ -f "$PROJECT_DIR/assets/icon.png" ]; then
    cp "$PROJECT_DIR/assets/icon.png" "$ICON_DIR/AiPhotoManager.png"
elif [ -f "$PROJECT_DIR/assets/icon.ico" ]; then
    # Convert ico → png if ImageMagick is available
    if command -v convert &>/dev/null; then
        convert "$PROJECT_DIR/assets/icon.ico[0]" "$ICON_DIR/AiPhotoManager.png" 2>/dev/null || true
    fi
fi

# ── Create venv + install deps ─────────────────────────────────
VENV_DIR="$INSTALL_DIR/venv"
if [ ! -d "$VENV_DIR" ]; then
    echo "[INFO] Creating virtual environment…"
    "$PYTHON" -m venv "$VENV_DIR"
fi

echo "[INFO] Installing dependencies (may take several minutes on first run)…"
"$VENV_DIR/bin/python" -m pip install --upgrade pip --quiet
"$VENV_DIR/bin/pip" install --no-deps -r "$INSTALL_DIR/requirements.txt"
touch "$VENV_DIR/.deps_installed"

# ── Write the launch script ────────────────────────────────────
mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/AiPhotoManager" <<LAUNCHER
#!/usr/bin/env bash
# AI Photo Manager launcher
INSTALL_DIR="$INSTALL_DIR"
VENV_PYTHON="\$INSTALL_DIR/venv/bin/python"
PORT=8501
URL="http://localhost:\$PORT"

# Reinstall deps if requirements changed (e.g. after update)
MARKER="\$INSTALL_DIR/venv/.deps_installed"
REQS="\$INSTALL_DIR/requirements.txt"
if [ "\$REQS" -nt "\$MARKER" ]; then
    echo "Updating dependencies…"
    "\$VENV_PYTHON" -m pip install --no-deps -r "\$REQS" --quiet
    touch "\$MARKER"
fi

cd "\$INSTALL_DIR"
"\$VENV_PYTHON" -m streamlit run "\$INSTALL_DIR/app.py" \\
    --server.headless=true \\
    --server.port=\$PORT \\
    --browser.gatherUsageStats=false &
STREAMLIT_PID=\$!

# Wait for server to be ready
for i in \$(seq 1 60); do
    if nc -z localhost \$PORT 2>/dev/null; then break; fi
    sleep 1
done

# Open browser
if command -v xdg-open &>/dev/null; then
    xdg-open "\$URL"
elif command -v gnome-open &>/dev/null; then
    gnome-open "\$URL"
fi

wait \$STREAMLIT_PID
LAUNCHER
chmod +x "$BIN_DIR/AiPhotoManager"

# ── Create .desktop file ───────────────────────────────────────
mkdir -p "$DESKTOP_DIR"
ICON_PATH="$ICON_DIR/AiPhotoManager.png"
[ -f "$ICON_PATH" ] || ICON_PATH="image-x-generic"

cat > "$DESKTOP_DIR/AiPhotoManager.desktop" <<DESKTOP
[Desktop Entry]
Version=1.0
Type=Application
Name=AI Photo Manager
Comment=Intelligent photo library and sorting tool
Exec=$BIN_DIR/AiPhotoManager
Icon=$ICON_PATH
Terminal=false
Categories=Graphics;Photography;
Keywords=photo;image;sort;ai;face;
StartupNotify=true
DESKTOP

# Make .desktop trusted on GNOME/Ubuntu
chmod +x "$DESKTOP_DIR/AiPhotoManager.desktop"
command -v update-desktop-database &>/dev/null && \
    update-desktop-database "$DESKTOP_DIR" 2>/dev/null || true

echo ""
echo "============================================================"
echo "  Installation complete!"
echo ""
echo "  • Launch from app menu: search 'AI Photo Manager'"
echo "  • Or run from terminal: AiPhotoManager"
echo "  • Installed at: $INSTALL_DIR"
echo "============================================================"
