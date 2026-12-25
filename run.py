"""Starts Panna. The first run installs what it needs; after that it starts straight away.

    python run.py            open http://localhost:8800
    python run.py --port 9000 --no-browser
"""
import argparse
import hashlib
import os
import subprocess
import sys
import threading
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def environment() -> Path:
    # Windows cannot load libraries from very long paths, so use the home folder when this one is deep.
    folder = ROOT / ".venv" if os.name != "nt" or len(str(ROOT)) < 90 else Path.home() / ".panna" / "venv"
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    wanted = hashlib.sha256((ROOT / "requirements.txt").read_bytes()).hexdigest()
    stamp = folder / "panna-installed.txt"
    if not python.exists() or not stamp.exists() or stamp.read_text() != wanted:
        print(f"First start: installing into {folder}. This takes a few minutes...", flush=True)
        if not python.exists():
            venv.create(folder, with_pip=True)
        subprocess.run([str(python), "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", str(ROOT / "requirements.txt")], check=True)
        stamp.write_text(wanted)
    return python


def main() -> None:
    if sys.version_info < (3, 11):
        sys.exit("Panna needs Python 3.11 or newer.")
    ap = argparse.ArgumentParser(description="Start Panna")
    ap.add_argument("--port", type=int, default=8800)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    env = {**os.environ, "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "PYTHONUTF8": "1"}
    python = environment()
    url = f"http://localhost:{args.port}"
    print(f"Panna is starting at {url}  (press Ctrl+C to stop)", flush=True)
    if not (Path.home() / ".panna" / "models").exists() and not env.get("PANNA_MODELS"):
        print("The search models (about 240 MB) are downloaded once, while Panna starts.", flush=True)
    if not args.no_browser:
        threading.Timer(4, webbrowser.open, [url]).start()
    try:
        sys.exit(subprocess.run([str(python), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(args.port), "--log-level", "warning"], cwd=ROOT, env=env).returncode)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
