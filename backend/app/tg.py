"""Telegram bot + Mini App support.

The bot token is read ONLY from the BOT_TOKEN environment variable. It is never
written to disk, logged or returned by any endpoint.
"""
import hashlib
import hmac
import json
import os
import random
import time
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ENABLED = bool(TOKEN)
PUBLIC_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
MAX_AGE = 60 * 60 * 24  # initData must be at most one day old


def webhook_secret() -> str:
    """Header secret derived from the token (A-Za-z0-9 only, 40 chars)."""
    return hashlib.sha256(("nurhifz-webhook:" + TOKEN).encode()).hexdigest()[:40]


def verify_init_data(init_data: str, token: str | None = None, now: float | None = None) -> dict | None:
    """Validate Telegram WebApp initData (HMAC-SHA256). Returns the Telegram user dict or None."""
    token = token if token is not None else TOKEN
    if not token or not init_data or len(init_data) > 4096:
        return None
    pairs = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    got = pairs.pop("hash", "")
    if not got:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    want = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got):
        return None
    try:
        if (now or time.time()) - int(pairs.get("auth_date", "0")) > MAX_AGE:
            return None
        user = json.loads(pairs.get("user", ""))
        return user if isinstance(user, dict) and isinstance(user.get("id"), int) else None
    except Exception:
        return None


def call(method: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/{method}",
        data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def setup() -> str:
    """Best effort: webhook, menu button and commands. Never raises, never logs the token."""
    if not ENABLED:
        return "disabled"
    if not PUBLIC_URL.startswith("https://"):
        return "no public https url"
    try:
        call("setWebhook", {"url": PUBLIC_URL + "/api/tg/webhook", "secret_token": webhook_secret(),
                            "allowed_updates": ["message"], "drop_pending_updates": True})
        call("setChatMenuButton", {"menu_button": {"type": "web_app", "text": "Nur Hifz",
                                                    "web_app": {"url": PUBLIC_URL}}})
        call("setMyCommands", {"commands": [
            {"command": "start", "description": "Ilovani ochish"},
            {"command": "hadis", "description": "Tasodifiy hadis (manbasi bilan)"},
            {"command": "help", "description": "Yordam"}]})
        return "ok"
    except Exception as e:  # do not include e: some errors carry the request URL
        return "error:" + type(e).__name__


_HAD: list = []


def _hadiths(frontend: Path) -> list:
    global _HAD
    if not _HAD:
        try:
            _HAD = json.loads((frontend / "hadith1000.json").read_text(encoding="utf-8"))["items"]
        except Exception:
            _HAD = []
    return _HAD


def _button(text="Nur Hifz ilovasini ochish"):
    if not PUBLIC_URL:
        return None
    return {"inline_keyboard": [[{"text": text, "web_app": {"url": PUBLIC_URL}}]]}


def handle_update(upd: dict, frontend: Path) -> None:
    msg = upd.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if not chat or not text.startswith("/"):
        return
    cmd = text.split()[0].split("@")[0].lower()
    if cmd in ("/start", "/app"):
        out = ("Assalomu alaykum! Nur Hifz — duo, sura va hadislarni yodlash va ma'nosini tushunish uchun ilova.\n\n"
               "Quyidagi tugma ilovani Telegram ichida ochadi.")
    elif cmd == "/hadis":
        hs = _hadiths(frontend)
        if hs:
            h = random.choice(hs)
            out = (f"{h['uz']}\n\nRovi: {h['rawi']}\nManba: Sahih al-Buxoriy, «{h['kitob']}» kitobi, "
                   f"raqam {h['no']} (ma'lumotlar bazasi nashri).\n"
                   "O'zbekcha ma'no mazmuniy tarjima, ustoz tomonidan tekshirilmagan.")
        else:
            out = "Hadislar hozircha mavjud emas."
    else:
        out = "Buyruqlar: /start — ilovani ochish, /hadis — tasodifiy hadis."
    body = {"chat_id": chat, "text": out[:3900]}
    kb = _button()
    if kb:
        body["reply_markup"] = kb
    try:
        call("sendMessage", body)
    except Exception:
        pass
