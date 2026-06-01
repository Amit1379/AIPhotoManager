"""
AI Photo Manager — Launcher
========================
Stdlib-only entry point compiled by PyInstaller into a small launcher.exe.
Responsibilities:
  1. Locate (or create) a Python venv next to the install directory.
  2. On first run: create venv + pip install --no-deps -r requirements.txt.
  3. Start Streamlit in a subprocess using the venv interpreter.
  4. Open the browser once the server is ready.
  5. Show a small tkinter status window with a Stop button.
  6. Clean up on exit.

No third-party imports — only stdlib — so PyInstaller output is tiny (~8 MB).
"""

import os
import sys
import socket
import subprocess
import threading
import time
import webbrowser
import pathlib
import shutil
import tkinter as tk
from tkinter import ttk, messagebox

# ── Paths ─────────────────────────────────────────────────────────────────────
# When frozen by PyInstaller (--onedir), sys.executable is launcher.exe and
# sys._MEIPASS is the _internal/ subfolder where data files are bundled.
# APP_DIR is always the folder that contains launcher.exe.
if getattr(sys, 'frozen', False):
    APP_DIR   = pathlib.Path(sys.executable).parent
    _MEIPASS  = pathlib.Path(sys._MEIPASS)          # _internal/ dir
else:
    APP_DIR   = pathlib.Path(__file__).parent.resolve()
    _MEIPASS  = APP_DIR

VENV_DIR = APP_DIR / "venv"

def _find_resource(filename: str) -> pathlib.Path:
    """
    Locate a bundled resource file.
    Search order:
      1. Next to launcher.exe  (Inno Setup install, or dev run from project root)
      2. Inside _internal/     (PyInstaller data bundle — running from dist\launcher\)
    """
    p = APP_DIR / filename
    if p.exists():
        return p
    p = _MEIPASS / filename
    if p.exists():
        return p
    # Return the APP_DIR path anyway so error messages show a sensible location
    return APP_DIR / filename

REQS_FILE  = _find_resource("requirements.txt")
APP_SCRIPT = _find_resource("app.py")
PORT           = 8501
APP_TITLE      = "AI Photo Manager"
APP_URL        = f"http://localhost:{PORT}"

# Platform-specific venv Python / pip paths
if sys.platform == "win32":
    VENV_PYTHON = VENV_DIR / "Scripts" / "python.exe"
    VENV_PIP    = VENV_DIR / "Scripts" / "pip.exe"
else:
    VENV_PYTHON = VENV_DIR / "bin" / "python"
    VENV_PIP    = VENV_DIR / "bin" / "pip"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _find_system_python() -> str:
    """Return a path to Python 3.10+ on the host system."""
    candidates = []

    # Prefer the Python that launched this script (non-frozen only)
    if not getattr(sys, 'frozen', False):
        candidates.append(sys.executable)

    # Common Windows locations
    if sys.platform == "win32":
        for ver in ("3.14", "3.13", "3.12", "3.11", "3.10"):
            for base in (
                pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python",
                pathlib.Path("C:/Python"),
                pathlib.Path("C:/Program Files/Python"),
            ):
                for leaf in (f"Python{ver.replace('.','')}", f"Python{ver}"):
                    p = base / leaf / "python.exe"
                    if p.exists():
                        candidates.append(str(p))
        candidates += ["python", "python3"]
    else:
        for ver in ("3.14", "3.13", "3.12", "3.11", "3.10"):
            candidates += [f"python{ver}", f"/usr/local/bin/python{ver}",
                           f"/usr/bin/python{ver}"]
        candidates += ["python3", "python"]

    for c in candidates:
        try:
            result = subprocess.run(
                [c, "-c",
                 "import sys; v=sys.version_info; "
                 "print(f'{v.major}.{v.minor}'); "
                 "exit(0 if v >= (3,10) else 1)"],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                return c
        except Exception:
            pass

    return ""


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


# ── Main launcher class ───────────────────────────────────────────────────────

class LauncherApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title(APP_TITLE)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Centre window
        w, h = 480, 240
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")

        # ── UI ──
        frame = tk.Frame(self.root, padx=20, pady=20)
        frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(frame, text=APP_TITLE, font=("Segoe UI", 16, "bold")).pack(pady=(0, 4))

        self.status_var = tk.StringVar(value="Initialising…")
        tk.Label(frame, textvariable=self.status_var, font=("Segoe UI", 10),
                 wraplength=440, justify=tk.LEFT).pack(pady=(0, 8))

        self.progress = ttk.Progressbar(frame, mode="indeterminate", length=440)
        self.progress.pack(pady=(0, 12))
        self.progress.start(12)

        btn_frame = tk.Frame(frame)
        btn_frame.pack()

        self.open_btn = tk.Button(
            btn_frame, text="Open Browser", font=("Segoe UI", 10),
            command=self._open_browser, state=tk.DISABLED, width=14
        )
        self.open_btn.pack(side=tk.LEFT, padx=6)

        self.stop_btn = tk.Button(
            btn_frame, text="Stop & Exit", font=("Segoe UI", 10),
            command=self._on_close, width=14
        )
        self.stop_btn.pack(side=tk.LEFT, padx=6)

        self._proc: subprocess.Popen | None = None
        self._running = True

        # Kick off background setup
        t = threading.Thread(target=self._setup_and_launch, daemon=True)
        t.start()

    # ── Background thread ─────────────────────────────────────────────────────

    def _set_status(self, msg: str):
        self.root.after(0, lambda: self.status_var.set(msg))

    def _setup_and_launch(self):
        # pip output is always written here so failures are diagnosable
        pip_log = APP_DIR / "pip_install.log"

        try:
            # 1. Ensure venv exists
            if not VENV_PYTHON.exists():
                self._set_status("Creating virtual environment (first run — may take a minute)…")
                py = _find_system_python()
                if not py:
                    self._fatal(
                        "Python 3.10+ not found on this system.\n\n"
                        "Please install Python from https://python.org and re-launch."
                    )
                    return
                result = subprocess.run(
                    [py, "-m", "venv", str(VENV_DIR)],
                    capture_output=True, text=True
                )
                if result.returncode != 0:
                    self._fatal(f"Failed to create venv:\n{result.stderr[-800:]}")
                    return

            # 2. Install / update dependencies when requirements.txt is newer than marker
            marker = VENV_DIR / ".deps_installed"
            reqs_mtime  = REQS_FILE.stat().st_mtime if REQS_FILE.exists() else 0
            marker_mtime = marker.stat().st_mtime    if marker.exists()    else 0

            if reqs_mtime > marker_mtime:
                self._set_status(
                    "Installing dependencies — first run may take several minutes…\n"
                    f"Progress logged to: {pip_log.name}"
                )

                # Always upgrade pip first to get the best wheel resolver
                subprocess.run(
                    [str(VENV_PYTHON), "-m", "pip", "install", "--upgrade", "pip"],
                    capture_output=True, text=True
                )

                # Install all packages WITH dependency resolution.
                # Exact version pins in requirements.txt keep resolution fast;
                # NOT using --no-deps so transitive deps (e.g. streamlit's click,
                # tornado, rich, etc.) are installed correctly.
                # torch==x.x.x+cpu wheels are only on PyTorch's own index,
                # not PyPI — add it as an extra source so pip can find them.
                with open(pip_log, "w", encoding="utf-8") as log_fh:
                    proc = subprocess.Popen(
                        [str(VENV_PIP), "install",
                         "--extra-index-url", "https://download.pytorch.org/whl/cpu",
                         "-r", str(REQS_FILE)],
                        stdout=log_fh,
                        stderr=subprocess.STDOUT,
                        text=True,
                    )
                    proc.wait()

                if proc.returncode != 0:
                    tail = self._tail_log(pip_log, 30)
                    self._fatal(
                        f"Dependency installation failed (exit {proc.returncode}).\n\n"
                        f"{tail}\n\n"
                        f"Full log: {pip_log}\n"
                        "Ensure you have an internet connection and Python 3.10+."
                    )
                    return

                # Sanity-check: verify streamlit is importable before proceeding
                chk = subprocess.run(
                    [str(VENV_PYTHON), "-c", "import streamlit"],
                    capture_output=True, text=True
                )
                if chk.returncode != 0:
                    tail = self._tail_log(pip_log, 20)
                    self._fatal(
                        "Streamlit was not installed correctly.\n\n"
                        f"{chk.stderr.strip()}\n\n"
                        f"Full pip log: {pip_log}"
                    )
                    return

                marker.write_text(str(time.time()))

            # 3. Kill any stale process on the port
            if _port_open("localhost", PORT):
                self._set_status(f"Port {PORT} is busy — waiting for it to free…")
                for _ in range(15):
                    time.sleep(1)
                    if not _port_open("localhost", PORT):
                        break
                else:
                    self._fatal(
                        f"Port {PORT} is already in use by another process.\n"
                        "Close it and try again."
                    )
                    return

            # 4. Launch Streamlit — log output to file so errors are always readable
            streamlit_log = APP_DIR / "streamlit.log"
            self._set_status("Starting AI Photo Manager server…")
            env = os.environ.copy()
            env["STREAMLIT_SERVER_HEADLESS"] = "true"
            env["STREAMLIT_SERVER_PORT"] = str(PORT)
            env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"

            # cwd must be the directory that contains app.py so that
            # relative imports (scanner, extractors, etc.) resolve correctly.
            # When running from dist\launcher\, app.py is in _internal/.
            app_cwd = str(APP_SCRIPT.parent)

            # Also inject that directory into PYTHONPATH so all sibling
            # modules are importable regardless of working directory.
            env["PYTHONPATH"] = app_cwd + os.pathsep + env.get("PYTHONPATH", "")

            sl_log_fh = open(streamlit_log, "w", encoding="utf-8")
            self._proc = subprocess.Popen(
                [str(VENV_PYTHON), "-m", "streamlit", "run",
                 str(APP_SCRIPT),
                 "--server.headless=true",
                 "--server.address=localhost",
                 f"--server.port={PORT}",
                 "--browser.gatherUsageStats=false"],
                cwd=app_cwd,
                env=env,
                stdout=sl_log_fh,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            )

            # 5. Wait until server is ready (up to 60 s)
            for i in range(60):
                if self._proc.poll() is not None:
                    sl_log_fh.flush()
                    tail = self._tail_log(streamlit_log, 30)
                    self._fatal(
                        f"Streamlit exited unexpectedly.\n\n{tail}\n\n"
                        f"Full log: {streamlit_log}"
                    )
                    return
                if _port_open("localhost", PORT):
                    break
                self._set_status(f"Waiting for server… ({i+1}s)")
                time.sleep(1)
            else:
                self._fatal("Server did not start within 60 seconds.")
                return

            # 6. Ready!
            self._set_status(f"✅  Running at {APP_URL}\nClose this window to stop the server.")
            self.root.after(0, self._on_ready)
            webbrowser.open(APP_URL)

        except Exception as exc:
            self._fatal(f"Unexpected error:\n{exc}")

    @staticmethod
    def _tail_log(path: pathlib.Path, n: int = 30) -> str:
        """Return the last n lines of a log file as a string."""
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-n:])
        except Exception:
            return "(log unavailable)"

    def _fatal(self, msg: str):
        self._set_status(f"❌  {msg}")
        self.root.after(0, lambda: (
            self.progress.stop(),
            messagebox.showerror(APP_TITLE, msg)
        ))

    def _on_ready(self):
        self.progress.stop()
        self.progress.config(mode="determinate", value=100)
        self.open_btn.config(state=tk.NORMAL)

    def _open_browser(self):
        webbrowser.open(APP_URL)

    def _on_close(self):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._running = False
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    LauncherApp().run()
