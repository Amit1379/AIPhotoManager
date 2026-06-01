#!/usr/bin/env bash
# ============================================================
# AI Photo Manager — macOS App Bundle Installer
# ============================================================
# Creates a proper macOS .app bundle in /Applications that
# users can double-click from Finder.
#
# Usage (from the project root):
#   chmod +x build/install_macos.sh
#   ./build/install_macos.sh
#
# Requirements:
#   • Python 3.10+ on PATH (Homebrew or python.org .pkg)
#   • Internet connection (first run downloads pip packages)
# ============================================================

set -euo pipefail

APP_NAME="AI Photo Manager"
APP_BUNDLE_NAME="AiPhotoManager.app"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
INSTALL_DIR="/Applications/${APP_BUNDLE_NAME}"
CONTENTS="${INSTALL_DIR}/Contents"
MACOS="${CONTENTS}/MacOS"
RESOURCES="${CONTENTS}/Resources"

echo "============================================================"
echo "  AI Photo Manager — macOS Installer"
echo "============================================================"

# ── Find Python ────────────────────────────────────────────────
PYTHON=""
for py in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$py" &>/dev/null; then
        VER=$("$py" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
        MAJOR=$(echo "$VER" | cut -d. -f1)
        MINOR=$(echo "$VER" | cut -d. -f2)
        if [ "$MAJOR" -ge 3 ] && [ "$MINOR" -ge 10 ]; then
            PYTHON="$py"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "[ERROR] Python 3.10+ not found."
    echo "        Install via: brew install python@3.12"
    echo "        Or download from: https://python.org"
    exit 1
fi
echo "[OK] Using Python: $PYTHON ($VER)"

# ── Create .app structure ──────────────────────────────────────
echo "[INFO] Creating app bundle at $INSTALL_DIR …"
sudo rm -rf "$INSTALL_DIR"
sudo mkdir -p "$MACOS" "$RESOURCES"

# Info.plist
sudo tee "$CONTENTS/Info.plist" > /dev/null <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>           <string>AI Photo Manager</string>
    <key>CFBundleDisplayName</key>    <string>AI Photo Manager</string>
    <key>CFBundleIdentifier</key>     <string>com.aiphotomgr.core</string>
    <key>CFBundleVersion</key>        <string>1.0.0</string>
    <key>CFBundleShortVersionString</key><string>1.0.0</string>
    <key>CFBundleExecutable</key>     <string>aiphotomgr</string>
    <key>CFBundlePackageType</key>    <string>APPL</string>
    <key>LSMinimumSystemVersion</key> <string>11.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSRequiresAquaSystemAppearance</key><false/>
</dict>
</plist>
PLIST

# Copy application sources into Resources
echo "[INFO] Copying application sources…"
SRC_FILES=(
    app.py scanner.py extractors.py semantic.py database.py
    config.py app_logger.py backfill.py watcher.py launcher.py
    security.py auth_gate.py
    requirements.txt
)
for f in "${SRC_FILES[@]}"; do
    sudo cp "$PROJECT_DIR/$f" "$RESOURCES/"
done
sudo cp -r "$PROJECT_DIR/.streamlit" "$RESOURCES/"

# Write the launcher shell script (the actual .app executable)
sudo tee "$MACOS/aiphotomgr" > /dev/null <<'LAUNCHER'
#!/usr/bin/env bash
# macOS .app launcher — runs inside Resources/
BUNDLE_DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"
VENV_DIR="$BUNDLE_DIR/venv"
VENV_PYTHON="$VENV_DIR/bin/python"
REQS="$BUNDLE_DIR/requirements.txt"
APP_SCRIPT="$BUNDLE_DIR/app.py"
PORT=8501
URL="http://localhost:$PORT"
LOG="$BUNDLE_DIR/launcher.log"

exec > "$LOG" 2>&1

# Find system Python
SYSTEM_PY=""
for py in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$py" &>/dev/null; then
        MAJOR=$("$py" -c "import sys; print(sys.version_info.major)")
        MINOR=$("$py" -c "import sys; print(sys.version_info.minor)")
        if [ "$MAJOR" -ge 3 ] && [ "$MINOR" -ge 10 ]; then
            SYSTEM_PY="$py"
            break
        fi
    fi
done

if [ -z "$SYSTEM_PY" ]; then
    osascript -e 'display alert "AI Photo Manager" message "Python 3.10+ is required. Install from python.org or via Homebrew: brew install python@3.12"'
    exit 1
fi

# Create venv on first run
if [ ! -f "$VENV_PYTHON" ]; then
    osascript -e 'display notification "Creating virtual environment (first run)…" with title "AI Photo Manager"'
    "$SYSTEM_PY" -m venv "$VENV_DIR"
fi

# Install deps if requirements changed
MARKER="$VENV_DIR/.deps_installed"
if [ "$REQS" -nt "$MARKER" ]; then
    osascript -e 'display notification "Installing dependencies (first run — may take several minutes)…" with title "AI Photo Manager"'
    "$VENV_PYTHON" -m pip install --upgrade pip --quiet
    "$VENV_PYTHON" -m pip install --no-deps -r "$REQS" --quiet
    touch "$MARKER"
fi

# Start Streamlit
cd "$BUNDLE_DIR"
"$VENV_PYTHON" -m streamlit run "$APP_SCRIPT" \
    --server.headless=true \
    --server.port=$PORT \
    --browser.gatherUsageStats=false &
STREAMLIT_PID=$!

# Wait for server
for i in $(seq 1 60); do
    if nc -z localhost $PORT 2>/dev/null; then break; fi
    sleep 1
done

open "$URL"

osascript -e "display notification \"Running at $URL\" with title \"AI Photo Manager\""

wait $STREAMLIT_PID
LAUNCHER

sudo chmod +x "$MACOS/aiphotomgr"

# ── Create venv for the app ────────────────────────────────────
echo "[INFO] Setting up Python venv in app bundle…"
VENV_IN_BUNDLE="$RESOURCES/venv"
"$PYTHON" -m venv "$VENV_IN_BUNDLE"
sudo chown -R "$(whoami)" "$VENV_IN_BUNDLE"

echo "[INFO] Installing dependencies (this may take several minutes)…"
"$VENV_IN_BUNDLE/bin/python" -m pip install --upgrade pip --quiet
"$VENV_IN_BUNDLE/bin/pip" install --no-deps -r "$PROJECT_DIR/requirements.txt"
touch "$VENV_IN_BUNDLE/.deps_installed"

echo ""
echo "============================================================"
echo "  Installation complete!"
echo "  Open Finder → Applications → AI Photo Manager"
echo "  Or run: open /Applications/AiPhotoManager.app"
echo "============================================================"
