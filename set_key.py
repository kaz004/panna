"""Saves a Google Gemini key in the .env file. The key is not shown while you paste it.

    python set_key.py
"""
import getpass
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
URL = "https://generativelanguage.googleapis.com/v1beta/openai"


def call(key: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(f"{URL}/{path}", json.dumps(body).encode() if body else None,
                                 {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.load(r)


def main() -> None:
    print("\nPaste your Gemini key and press Enter. Nothing shows while you paste: that is normal.")
    key = "".join(c for c in getpass.getpass("Gemini key: ") if c.isprintable()).strip()
    if len(key) < 20 or re.search(r"\s", key):
        raise SystemExit("That does not look like a full key. Nothing was saved. Run this again.")
    env = ROOT / ".env"
    text = (env if env.exists() else ROOT / ".env.example").read_text(encoding="utf-8")
    model = re.search(r"^#?\s*LLM_MODEL=(gemini\S+)", text, re.M)
    model = model[1] if model else "gemini-flash-latest"
    backup = re.search(r"^#?\s*LLM_BACKUP_MODEL=(gemini\S+)", text, re.M)
    try:
        call(key, "chat/completions", {"model": model, "messages": [{"role": "user", "content": "Say OK"}]})
        print(f"The key works with {model}.")
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            raise SystemExit(f"Google refused this key ({e.code}). Nothing was saved. Copy the key again and rerun this.")
        print(f"Google answered with error {e.code} for {model}. The key is saved anyway.")
        if e.code == 404:
            names = [m["id"].removeprefix("models/") for m in call(key, "models").get("data", [])]
            print("Models your key can use:", ", ".join(n for n in names if "flash" in n) or ", ".join(names[:20]))
    except OSError:
        print("Google could not be reached, so the key was not checked. It is saved anyway.")
    for name, value in (("LLM_API_KEY", key), ("LLM_BASE_URL", URL), ("LLM_MODEL", model), ("LLM_BACKUP_MODEL", backup[1] if backup else "")):
        line = f"{name}={value}"
        text, n = re.subn(rf"^{name}=.*$", lambda _: line, text, count=1, flags=re.M)
        if not n:
            text += f"\n{line}\n"
    env.write_text(text, encoding="utf-8")
    print("Saved in .env. Now start Panna with: python run.py\n")


if __name__ == "__main__":
    main()
