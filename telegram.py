"""إرسال رسائل تليجرام."""
import logging
import time

import requests

log = logging.getLogger("tracker.telegram")
API = "https://api.telegram.org/bot{token}/{method}"


class TelegramError(Exception):
    pass


def send_message(token: str, chat_id: str, text: str, timeout: int = 15, retries: int = 3) -> None:
    if not token or not chat_id:
        raise TelegramError("TELEGRAM_BOT_TOKEN أو TELEGRAM_CHAT_ID مش متظبطين في .env")
    url = API.format(token=token, method="sendMessage")
    payload = {
        "chat_id": chat_id,
        "text": text[:4096],
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    last_error = "?"
    for attempt in range(retries):
        try:
            resp = requests.post(url, data=payload, timeout=timeout)
            if resp.status_code == 200:
                return
            last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if resp.status_code in (400, 401, 403, 404):
                break  # غلط في التوكن أو الشات، مفيش فايدة من التكرار
        except requests.RequestException as exc:
            last_error = str(exc)
        time.sleep(2 * (attempt + 1))
    raise TelegramError(f"فشل إرسال رسالة تليجرام: {last_error}")


def get_updates(token: str, offset: int = 0, timeout: int = 25) -> list[dict]:
    """بيجيب الرسايل الجديدة للبوت (long polling) عشان الأوامر وآي دي الشات."""
    if not token:
        raise TelegramError("حط TELEGRAM_BOT_TOKEN الأول")
    params = {"timeout": max(0, timeout - 5)}
    if offset:
        params["offset"] = offset
    resp = requests.get(API.format(token=token, method="getUpdates"), params=params, timeout=timeout + 10)
    data = resp.json()
    if not data.get("ok"):
        raise TelegramError(f"تليجرام رد بخطأ: {data}")
    return data.get("result", [])


def get_chat_ids(token: str, timeout: int = 20) -> list[dict]:
    """بترجع الشاتات اللي كلّمت البوت (مفيدة عشان تعرف الآي دي بتاعك)."""
    if not token:
        raise TelegramError("حط TELEGRAM_BOT_TOKEN الأول")
    resp = requests.get(API.format(token=token, method="getUpdates"), timeout=timeout)
    data = resp.json()
    if not data.get("ok"):
        raise TelegramError(f"تليجرام رد بخطأ: {data}")
    found, seen = [], set()
    for update in data.get("result", []):
        for key in ("message", "channel_post", "edited_message"):
            chat = update.get(key, {}).get("chat")
            if not chat:
                continue
            cid = chat.get("id")
            if cid in seen:
                continue
            seen.add(cid)
            name = chat.get("title") or " ".join(
                part for part in (chat.get("first_name"), chat.get("last_name")) if part
            )
            found.append({"id": cid, "type": chat.get("type"), "name": name or chat.get("username", "")})
    return found
