"""Demo login with seeded users. A real rollout would use Incedo's single sign-on."""
import hashlib
import hmac
import json

from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import config

COOKIE, MAX_AGE = "dealmate_session", 8 * 3600
_signer = URLSafeTimedSerializer(config.SESSION_SECRET, salt="session")


def users() -> dict[str, dict]:
    return {u["id"]: u for u in json.loads((config.DATA / "clients" / "users.json").read_text("utf-8"))}


def login(uid: str, password: str) -> str | None:
    """Returns a signed session token, or None."""
    user = users().get(uid.strip().lower())
    salt, expected = (user["salt"], user["hash"]) if user else ("00" * 16, "")
    given = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
    return _signer.dumps(user["id"]) if hmac.compare_digest(given, expected) and user else None


def current(token: str | None) -> dict | None:
    try:
        user = users().get(_signer.loads(token or "", max_age=MAX_AGE))
    except BadSignature:
        return None
    return {"id": user["id"], "name": user["name"], "role": user["role"]} if user else None
