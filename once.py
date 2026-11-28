#!/usr/bin/env python3
"""دورة فحص واحدة — للجدولة (GitHub Actions أو cron)."""
import logging
import os

import amazon as amz
import monitor
import scan
import sitegen
import telegram
from config import Config, load_dotenv
from db import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def resolve_chat_id(cfg, store):
    if cfg.telegram_chat_id:
        return cfg.telegram_chat_id
    saved = store.state_get("chat_id")
    if saved:
        return saved
    if not cfg.telegram_token:
        return ""
    try:
        chats = telegram.get_chat_ids(cfg.telegram_token)
    except Exception as exc:  # noqa: BLE001
        print("مقدرتش أجيب الشات آي دي:", exc)
        return ""
    if chats:
        cid = str(chats[0]["id"])
        store.state_set("chat_id", cid)
        print("اتربط شات تليجرام:", cid)
        return cid
    try:
        import requests
        me = requests.get(f"https://api.telegram.org/bot{cfg.telegram_token}/getMe", timeout=15).json()
        up = requests.get(f"https://api.telegram.org/bot{cfg.telegram_token}/getUpdates", timeout=15).json()
        print("تشخيص: بوت", (me.get("result") or {}).get("username"), "| ok:", me.get("ok"),
              "| رسايل واصلة:", len(up.get("result", [])) if up.get("ok") else up)
    except Exception as exc:  # noqa: BLE001
        print("تشخيص فشل:", type(exc).__name__)
    return ""


def main() -> int:
    load_dotenv()
    cfg = Config.from_env()
    store = Store(cfg.db_path)
    seed = os.getenv("ASINS", "").replace(";", ",")
    for asin in [part.strip().upper() for part in seed.split(",") if part.strip()]:
        store.add(asin)
    cfg.telegram_chat_id = resolve_chat_id(cfg, store)
    client = amz.AmazonClient(cfg)

    def notify(text: str) -> None:
        if not (cfg.telegram_token and cfg.telegram_chat_id):
            print("مفيش توكن أو شات آي دي، التنبيه اتطبع بس:\n", text)
            return
        try:
            telegram.send_message(cfg.telegram_token, cfg.telegram_chat_id, text)
        except telegram.TelegramError as exc:
            print("التنبيه مخرجش:", exc)

    if store.state_get("welcomed") != "1" and cfg.telegram_token and cfg.telegram_chat_id:
        notify("✅ البوت اشتغل. هبعتلك تنبيه لما سعر موبايل أو إكسسوار من الأكثر مبيعاً على أمازون مصر ينزل 10% أو أكتر.")
        store.state_set("welcomed", "1")
    stats = scan.run(cfg, store.conn, client, notify)
    print("المسح خلص:", stats)
    try:
        print("الصفحة اتبنت، منتجات:", sitegen.build(store.conn, cfg.domain))
    except Exception as exc:  # noqa: BLE001
        print("بناء الصفحة فشل:", type(exc).__name__, exc)
    if store.products():
        stats = monitor.run_once(cfg, store, client, notify)
        print("الدورة خلصت:", stats)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
