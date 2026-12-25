import os
import tempfile

os.environ["PANNA_NO_ENV_FILE"] = "1"
os.environ["PANNA_DATA"] = tempfile.mkdtemp(prefix="panna-test-")
os.environ["PANNA_MAX_PAGES"] = "120"
os.environ.pop("LLM_API_KEY", None)
