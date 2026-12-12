"""Starts Photo Sorter in the background with no window (used by the CMS "Start Photo Sorter"
button, by Windows start-up and by the Desktop shortcut). Does nothing if it is already running."""
import os
import socket
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = int(os.environ.get("PHOTOSORTER_PORT", 5757))
NO_WINDOW, DETACHED = 0x08000000, 0x00000008


def running():
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
            return True
    except OSError:
        return False


if not running():
    if (ROOT / ".git").exists():  # pick up the latest version before starting (silently)
        try:
            subprocess.run(["git", "pull", "--ff-only", "-q"], cwd=ROOT, creationflags=NO_WINDOW, timeout=30)
        except Exception:
            pass
    py = ROOT / "venv" / "Scripts" / "pythonw.exe"
    subprocess.Popen([str(py), str(ROOT / "app.py"), "--no-browser"], cwd=ROOT,
                     creationflags=NO_WINDOW | DETACHED, close_fds=True)
