"""Settings from .env. Nothing here is logged or shown in the UI."""
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
VAR = Path(os.getenv("DEALMATE_VAR", ROOT / "var"))  # caches and saved results

load_dotenv(ROOT / ".env")


def get(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


# Outside the project on purpose: OneDrive can lock or copy a database file while it is in use.
DB_PATH = Path(get("DEALMATE_DB") or Path(os.getenv("LOCALAPPDATA") or Path.home()) / "dealmate" / "graph.lbug")

LLM_BASE_URL = get("LLM_BASE_URL").rstrip("/")
LLM_API_KEY = get("LLM_API_KEY")
LLM_MODEL = get("LLM_MODEL")

SEC_USER_AGENT = get("SEC_USER_AGENT")
TAVILY_API_KEY = get("TAVILY_API_KEY")

# A random fallback is safe: it only means logins end when the server restarts.
SESSION_SECRET = get("SESSION_SECRET") or secrets.token_hex(32)
