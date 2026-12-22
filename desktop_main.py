"""
desktop_main.py — entry point of the packaged app (AIPhotoManager.exe / MSIX).

Everything ships inside the build (Python, Streamlit, Torch, the AI models),
nothing is downloaded or installed on first run.

  AIPhotoManager.exe            small control window; starts the server, opens
                                the browser, stops everything on Quit
  AIPhotoManager.exe --serve N  the Streamlit server itself on localhost:N
                                (started by the control window as a child)

Only one copy runs at a time: starting it again just opens the browser.
"""

import os
import sys

APP_TITLE = "AI Photo Manager"
FROZEN = bool(getattr(sys, "frozen", False))
RESOURCE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def _data_dir():
    if os.environ.get("AIPM_DATA_DIR"):
        return os.path.abspath(os.environ["AIPM_DATA_DIR"])
    if FROZEN:
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "AIPhotoManager")
    return os.path.dirname(os.path.abspath(__file__))


DATA_DIR = _data_dir()
PORT_FILE = os.path.join(DATA_DIR, ".server-port")
_MUTEX = None


# ── Server (child process) ────────────────────────────────────────────
def _watch_parent(parent_pid):
    """Exit when the control window's process is gone, even if it was killed."""
    import ctypes
    import threading
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x00100000, False, parent_pid)     # SYNCHRONIZE
    if not handle:
        return

    def wait():
        k32.WaitForSingleObject(handle, 0xFFFFFFFF)
        os._exit(0)
    threading.Thread(target=wait, daemon=True, name="parent-watch").start()


def serve(port, parent_pid=None):
    os.makedirs(DATA_DIR, exist_ok=True)
    # A windowed exe has no console: send Streamlit's own output to a log file.
    log = open(os.path.join(DATA_DIR, "server.log"), "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    # Models are bundled; never reach out to the network for them.
    models = os.path.join(RESOURCE_DIR, "models")
    if os.path.isdir(models):
        os.environ.setdefault("TORCH_HOME", os.path.join(models, "torch"))
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("AIPM_DATA_DIR", DATA_DIR)
    if parent_pid and sys.platform == "win32":
        _watch_parent(parent_pid)
    # Windows reports a browser tab closing or reloading as an asyncio "error"; it is harmless.
    import logging

    class _NoResetNoise(logging.Filter):
        def filter(self, record):
            exc = record.exc_info[1] if record.exc_info else None
            return not isinstance(exc, ConnectionResetError)
    logging.getLogger("asyncio").addFilter(_NoResetNoise())
    os.chdir(RESOURCE_DIR)                 # .streamlit/config.toml (theme, security) is read from here

    from streamlit.web import bootstrap
    flags = {
        "server.port": port,
        "server.address": "localhost",     # loopback only — never exposed to the network
        "server.headless": True,
        "server.fileWatcherType": "none",
        "server.runOnSave": False,
        "global.developmentMode": False,   # required when frozen
        "browser.gatherUsageStats": False,
        "client.toolbarMode": "minimal",
        "client.showErrorDetails": False,
    }
    bootstrap.load_config_options(flag_options=flags)
    bootstrap.run(os.path.join(RESOURCE_DIR, "app.py"), False, [], flags)


# ── Control window (main process) ─────────────────────────────────────
def _free_port(preferred=8501):
    import socket
    for port in [preferred] + list(range(8502, 8600)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _healthy(port, timeout=1.0):
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/_stcore/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _single_instance():
    """True if this is the only copy; otherwise opens the running one and returns False."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    global _MUTEX                                             # keep the handle for the app's lifetime
    _MUTEX = k32.CreateMutexW(None, False, "Local\\AIPhotoManager.SingleInstance")
    if ctypes.get_last_error() != 183:                        # ERROR_ALREADY_EXISTS
        return True
    try:
        port = int(open(PORT_FILE).read().strip())
        if _healthy(port, 3):
            import webbrowser
            webbrowser.open(f"http://localhost:{port}")
    except (OSError, ValueError):
        pass
    return False


def main():
    import queue
    import subprocess
    import threading
    import time
    import tkinter as tk
    import webbrowser
    from tkinter import ttk

    if sys.platform == "win32" and not _single_instance():
        return
    os.makedirs(DATA_DIR, exist_ok=True)
    port = _free_port()
    with open(PORT_FILE, "w") as fh:
        fh.write(str(port))
    url = f"http://localhost:{port}"

    cmd = [sys.executable] + ([] if FROZEN else [os.path.abspath(__file__)]) + \
          ["--serve", str(port), "--parent", str(os.getpid())]
    proc = subprocess.Popen(cmd, cwd=RESOURCE_DIR,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    root = tk.Tk()
    root.title(APP_TITLE)
    root.geometry("380x150")
    root.resizable(False, False)
    ico = os.path.join(RESOURCE_DIR, "assets", "icon.ico")
    if os.path.exists(ico):
        try:
            root.iconbitmap(ico)
        except tk.TclError:
            pass
    frm = ttk.Frame(root, padding=16)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=APP_TITLE, font=("Segoe UI", 12, "bold")).pack(anchor="w")
    status = tk.StringVar(value="Starting… the first start can take up to a minute.")
    ttk.Label(frm, textvariable=status, wraplength=340).pack(anchor="w", pady=(4, 10))
    row = ttk.Frame(frm)
    row.pack(fill="x")
    open_btn = ttk.Button(row, text="Open in browser", state="disabled", command=lambda: webbrowser.open(url))
    open_btn.pack(side="left")

    def quit_app():
        status.set("Stopping…")
        root.update()
        try:
            proc.terminate()
            proc.wait(10)
        except Exception:
            proc.kill()
        try:
            os.remove(PORT_FILE)
        except OSError:
            pass
        root.destroy()

    ttk.Button(row, text="Quit", command=quit_app).pack(side="right")
    root.protocol("WM_DELETE_WINDOW", quit_app)

    # Tk is not thread-safe: the worker only posts messages, the main thread
    # applies them (calling Tk from another thread can crash the process).
    events = queue.Queue()

    def wait_ready():
        for _ in range(600):                       # up to 5 minutes
            if proc.poll() is not None:
                events.put(("status", "The app stopped unexpectedly. Details are in "
                            + os.path.join(DATA_DIR, "server.log")))
                return
            if _healthy(port):
                events.put(("ready", f"Running at {url}\nClose this window to stop the app."))
                return
            time.sleep(0.5)
        events.put(("status", "The app is taking too long to start. See "
                    + os.path.join(DATA_DIR, "server.log")))

    def pump():
        try:
            while True:
                kind, text = events.get_nowait()
                status.set(text)
                if kind == "ready":
                    open_btn.configure(state="normal")
                    webbrowser.open(url)
        except queue.Empty:
            pass
        if proc.poll() is not None and open_btn["state"] == "normal":
            status.set("The app stopped. Details are in " + os.path.join(DATA_DIR, "server.log"))
            open_btn.configure(state="disabled")
        root.after(250, pump)

    threading.Thread(target=wait_ready, daemon=True).start()
    root.after(250, pump)
    root.mainloop()


def _log_crash(where):
    import traceback
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "launcher.log"), "a", encoding="utf-8") as fh:
            fh.write(f"--- {where} crashed ---\n{traceback.format_exc()}\n")
    except OSError:
        pass


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--serve" in args:
        port = int(args[args.index("--serve") + 1])
        parent = int(args[args.index("--parent") + 1]) if "--parent" in args else None
        try:
            serve(port, parent)
        except Exception:
            _log_crash("server")
            raise
    else:
        try:
            main()
        except Exception:
            _log_crash("window")
            raise
