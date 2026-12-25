"""Settings. Everything comes from environment variables or the .env file next to run.py."""
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


if not os.environ.get("PANNA_NO_ENV_FILE"):
    _load_env(ROOT / ".env")


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name) or default)


DATA_DIR = Path(os.environ.get("PANNA_DATA") or ROOT / "data")
MODEL_DIR = Path(os.environ.get("PANNA_MODELS") or Path.home() / ".panna" / "models")

LLM_KEY = os.environ.get("LLM_API_KEY", "")
LLM_URL = (os.environ.get("LLM_BASE_URL") or "https://api.deepseek.com").rstrip("/")
LLM_MODEL = os.environ.get("LLM_MODEL") or "deepseek-flash"
LLM_BACKUP = os.environ.get("LLM_BACKUP_MODEL", "")  # asked when the first model is busy or too slow

SIGNUP_CODE = os.environ.get("PANNA_SIGNUP_CODE", "")
HTTPS = os.environ.get("PANNA_HTTPS", "") == "1"  # set when served over https, so cookies are secure-only
PROXY = os.environ.get("PANNA_PROXY", "") == "1"  # set behind Cloud Run, so limits count real visitors

MAX_FILE_MB = _int("PANNA_MAX_FILE_MB", 25)
MAX_PAGES = _int("PANNA_MAX_PAGES", 400)
MAX_DOCS = _int("PANNA_MAX_DOCS", 40)
DAILY_QUESTIONS = _int("PANNA_DAILY_QUESTIONS", 200)

TESSERACT = os.environ.get("TESSERACT_CMD") or shutil.which("tesseract") or ""
