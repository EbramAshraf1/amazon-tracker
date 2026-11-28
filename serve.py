#!/usr/bin/env python3
"""نسخة الويب: المراقبة جوه خدمة ويب (Render أو أي استضافة).

الفرق عن run.py:
- بتفتح بورت HTTP عشان الاستضافة تعتبرها خدمة شغالة (صفحة حالة + /health).
- بتشغّل المراقبة في ثريد في الخلفية.
- بتعرف آي دي تليجرام لوحدها أول ما تبعت رسالة للبوت.
- أوامر من تليجرام: /add /list /price /remove /help
"""
import html as html_mod
import json
import logging
import os
import random
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))

import amazon as amz
import monitor
import telegram
from config import Config, load_dotenv
from db import Store

log = logging.getLogger("tracker.web")

STATUS = {
    "started_at": int(time.time()),
    "last_cycle": None,
    "last_stats": {},
    "last_error": None,
    "blocked": False,
    "cycles": 0,
}
LOCK = threading.Lock()

CFG = None
DB_PATH = "./data/tracker.db"


# ---------------------------------------------------------------- chat id
def known_chat_id(cfg, store) -> str:
    return (cfg.telegram_chat_id or store.state_get("chat_id") or "").strip()


def remember_chat_id(cfg, store, chat_id) -> None:
    cfg.telegram_chat_id = str(chat_id)
    store.state_set("chat_id", str(chat_id))


def make_notify(cfg, store):
    def notify(text: str) -> None:
        chat_id = known_chat_id(cfg, store)
        if not (cfg.telegram_token and chat_id):
            log.info("مفيش توكن/شات آي دي — الرسالة اتعرضت في اللوج:\n%s", text)
            return
        try:
            telegram.send_message(cfg.telegram_token, chat_id, text)
        except telegram.TelegramError as exc:
            log.error("التنبيه مخرجش: %s", exc)

    return notify


# ---------------------------------------------------------------- monitor
def monitor_loop(cfg, notify):
    store = Store(cfg.db_path)
    client = amz.AmazonClient(cfg)
    blocked_streak = 0
    while True:
        started = time.time()
        try:
            stats = monitor.run_once(cfg, store, client, notify)
        except Exception as exc:  # noqa: BLE001
            log.exception("الدورة فشلت بالكامل")
            stats = {"products": 0, "checked": 0, "alerts": 0, "blocks": 0, "errors": 1}
            with LOCK:
                STATUS["last_error"] = str(exc)[:300]

        with LOCK:
            STATUS["last_cycle"] = int(started)
            STATUS["last_stats"] = stats
            STATUS["cycles"] += 1
            STATUS["blocked"] = bool(stats.get("blocks"))

        if stats.get("blocks"):
            blocked_streak += 1
            if store.state_get("blocked") != "1":
                notify(
                    "⚠️ <b>أمازون بدأت تحجب الطلبات</b>\n"
                    "هوقف شوية وأرجع أحاول لوحدي. لو الحجب استمر، زوّد POLL_INTERVAL_SECONDS "
                    "أو شغّل البرنامج من نت أو سيرفر تاني."
                )
                store.state_set("blocked", "1")
            delay = min(cfg.max_backoff, cfg.poll_interval * (2 ** min(blocked_streak, 5)))
            delay += random.uniform(0, 60)
            log.warning("حجب متكرر (%d). هنام %.0f ثانية", blocked_streak, delay)
        else:
            if store.state_get("blocked") == "1":
                notify("✅ أمازون رجعت تستجيب، رجعت المراقبة طبيعية.")
                store.state_set("blocked", "0")
            blocked_streak = 0
            elapsed = time.time() - started
            delay = max(30.0, cfg.poll_interval - elapsed + random.uniform(-cfg.jitter, cfg.jitter))

        time.sleep(delay)


# ---------------------------------------------------------------- telegram
HELP_TEXT = (
    "<b>الأوامر</b>\n"
    "/add ASIN — يضيف منتج (ممكن تحدد سعر: /add ASIN 25000)\n"
    "/list — المنتجات اللي بتتابعها\n"
    "/price ASIN — يفحص منتج دلوقتي\n"
    "/remove ASIN — يوقف متابعة منتج"
)


def handle_command(cfg, store, notify, text: str) -> None:
    parts = (text or "").split()
    if not parts:
        return
    cmd = parts[0].split("@")[0].lower()

    if cmd in ("/start", "/help"):
        notify(HELP_TEXT)
        return

    if cmd == "/list":
        rows = store.products()
        if not rows:
            notify("مفيش منتجات. ابعت /add ASIN")
            return
        lines = ["📋 <b>المنتجات</b>"]
        for row in rows:
            title = (row["title"] or row["asin"])[:70]
            target = f" (مستهدف {monitor.money(row['target_price'])})" if row["target_price"] else ""
            lines.append(
                f"• {html_mod.escape(title)}\n  {monitor.money(row['last_new_price'])}{target} — <code>{row['asin']}</code>"
            )
        notify("\n".join(lines))
        return

    if cmd == "/add":
        if len(parts) < 2:
            notify("ابعت: /add ASIN (والـ ASIN هو الكود اللي في لينك المنتج)")
            return
        asin = parts[1].strip().upper()
        target = None
        if len(parts) > 2:
            try:
                target = float(parts[2].replace(",", ""))
            except ValueError:
                target = None
        client = amz.AmazonClient(cfg)
        title = price = None
        note = ""
        try:
            data = client.product(asin)
            title = data.get("title")
            price = data.get("price")
        except amz.Blocked:
            note = "\n⚠️ أمازون حجبت القراءة دلوقتي، هيتضاف وهقراه في الدورة الجاية."
        except amz.FetchError as exc:
            note = f"\n⚠️ مقدرتش أقرا الصفحة: {exc}"
        store.add(asin, target=target, title=title)
        msg = [f"✅ اتضاف <code>{asin}</code>"]
        if title:
            msg.append(html_mod.escape(title[:120]))
        if price:
            msg.append(f"السعر الحالي: {monitor.money(price)}")
        if target:
            msg.append(f"السعر المستهدف: {monitor.money(target)}")
        notify("\n".join(msg) + note)
        return

    if cmd == "/remove":
        if len(parts) < 2:
            notify("ابعت: /remove ASIN")
            return
        asin = parts[1].strip().upper()
        store.remove(asin)
        notify(f"اتوقفت متابعة <code>{asin}</code>")
        return

    if cmd == "/price":
        if len(parts) < 2:
            notify("ابعت: /price ASIN")
            return
        asin = parts[1].strip().upper()
        row = store.get(asin)
        if row is None:
            notify(f"<code>{asin}</code> مش في القايمة. ضيفه بـ /add")
            return
        client = amz.AmazonClient(cfg)
        try:
            result = monitor.check_product(cfg, store, client, row, notify)
            fresh = store.get(asin)
            notify(
                f"🔎 <code>{asin}</code>\n"
                f"السعر: {monitor.money(fresh['last_new_price'])}\n"
                f"أقل سعر مسجل: {monitor.money(fresh['lowest_new'])}\n"
                f"تنبيهات الدورة دي: {result['alerts']}"
            )
        except amz.Blocked:
            notify("⚠️ أمازون حجبت القراءة دلوقتي. هجرب تاني لوحدي بعد شوية.")
        except Exception as exc:  # noqa: BLE001
            notify(f"⚠️ حصل خطأ: {exc}")
        return

    notify("مش فاهم الأمر. ابعت /help")


def telegram_loop(cfg, notify):
    if not cfg.telegram_token:
        log.warning("مفيش TELEGRAM_BOT_TOKEN — أوامر تليجرام ومعرفة الآي دي متعطلة")
        return
    store = Store(cfg.db_path)
    offset = int(store.state_get("tg_offset") or 0)
    log.info("تليجرام شغال (offset=%s)", offset)
    while True:
        try:
            updates = telegram.get_updates(cfg.telegram_token, offset=offset, timeout=25)
        except Exception as exc:  # noqa: BLE001
            log.warning("getUpdates فشل: %s", exc)
            time.sleep(10)
            continue

        for update in updates:
            offset = max(offset, int(update.get("update_id", 0)) + 1)
            store.state_set("tg_offset", str(offset))
            message = update.get("message") or update.get("channel_post") or {}
            chat = message.get("chat") or {}
            chat_id = chat.get("id")
            if chat_id is None:
                continue
            if not known_chat_id(cfg, store):
                remember_chat_id(cfg, store, chat_id)
                name = chat.get("first_name") or chat.get("title") or ""
                log.info("اتربط شات تليجرام: %s (%s)", chat_id, name)
                notify("✅ تمام، الربط اشتغل. كل التنبيهات هتوصلك هنا.\nابعت /help تشوف الأوامر.")
                continue
            if str(chat_id) != str(known_chat_id(cfg, store)):
                log.info("رسالة من شات تاني (%s) — اتجاهلت", chat_id)
                continue
            handle_command(cfg, store, notify, message.get("text") or "")


# ---------------------------------------------------------------- keep alive
def keepalive_loop(public_url: str):
    target = public_url.rstrip("/") + "/health"
    log.info("keep-alive على %s", target)
    while True:
        time.sleep(600)
        try:
            requests.get(target, timeout=25)
        except Exception as exc:  # noqa: BLE001
            log.debug("keep-alive فشل: %s", exc)


# ---------------------------------------------------------------- web page
def page(cfg, store) -> str:
    rows = store.products()
    with LOCK:
        status = dict(STATUS)
    chat_id = known_chat_id(cfg, store) or "لسه مش متربط"
    last_cycle = (
        time.strftime("%Y-%m-%d %H:%M", time.localtime(status["last_cycle"]))
        if status["last_cycle"]
        else "-"
    )
    stats = status["last_stats"] or {}

    items = []
    for row in rows:
        title = html_mod.escape((row["title"] or row["asin"])[:90])
        target = monitor.money(row["target_price"]) if row["target_price"] else "—"
        items.append(
            f"<tr><td><a href='https://www.amazon.eg/dp/{row['asin']}' target='_blank'>{title}</a>"
            f"<div class='asin'>{row['asin']}</div></td>"
            f"<td class='num'>{monitor.money(row['last_new_price'])}</td>"
            f"<td class='num'>{monitor.money(row['lowest_new'])}</td>"
            f"<td class='num'>{monitor.money(row['last_used_best'])}</td>"
            f"<td class='num'>{target}</td></tr>"
        )
    if not items:
        items.append("<tr><td colspan='5' class='empty'>مفيش منتجات. ابعت /add ASIN على تليجرام.</td></tr>")

    blocked_note = (
        "<p class='warn'>⚠️ أمازون بتحجب الطلبات دلوقتي. البرنامج بيستنى ويرجع يحاول لوحده.</p>"
        if status["blocked"]
        else ""
    )
    chat_note = (
        "<p class='ok'>✅ تليجرام متربط.</p>"
        if known_chat_id(cfg, store)
        else "<p class='warn'>تليجرام لسه مش متربط: ابعت أي رسالة للبوت على تليجرام وهيتظبط لوحده.</p>"
    )

    return f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>مراقب أسعار أمازون مصر</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ font-family: system-ui, -apple-system, "Segoe UI", Tahoma, sans-serif; margin: 0; padding: 20px;
        background: #0f1115; color: #e8e8ea; }}
.wrap {{ max-width: 900px; margin: 0 auto; }}
h1 {{ font-size: 20px; margin: 0 0 4px; }}
.sub {{ color: #9aa0a6; font-size: 13px; margin-bottom: 18px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
th, td {{ padding: 9px 8px; border-bottom: 1px solid #24262c; text-align: right; vertical-align: top; }}
th {{ color: #9aa0a6; font-weight: 500; font-size: 12px; }}
td.num {{ font-variant-numeric: tabular-nums; white-space: nowrap; }}
.asin {{ color: #6b7280; font-size: 11px; font-family: ui-monospace, monospace; direction: ltr; text-align: right; }}
a {{ color: #7aa2f7; text-decoration: none; }}
.ok {{ color: #7bd88f; font-size: 13px; }}
.warn {{ color: #f0c674; font-size: 13px; }}
.meta {{ display: flex; gap: 18px; flex-wrap: wrap; color: #9aa0a6; font-size: 12px; margin: 14px 0 20px; }}
.empty {{ color: #9aa0a6; text-align: center; padding: 24px; }}
</style></head><body><div class="wrap">
<h1>مراقب أسعار أمازون مصر</h1>
<div class="sub">بيراقب الأسعار ويبعتلك تنبيه على تليجرام أول ما تنزل.</div>
{chat_note}{blocked_note}
<table>
<thead><tr><th>المنتج</th><th>آخر سعر</th><th>أقل سعر</th><th>أرخص مستعمل</th><th>مستهدف</th></tr></thead>
<tbody>{''.join(items)}</tbody></table>
<div class="meta">
<span>آخر فحص: {last_cycle}</span>
<span>عدد المنتجات: {len(rows)}</span>
<span>دورات: {status['cycles']}</span>
<span>تنبيهات آخر دورة: {stats.get('alerts', 0)}</span>
<span>أخطاء آخر دورة: {stats.get('errors', 0)}</span>
<span>شات تليجرام: {chat_id}</span>
</div>
</div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # هادي في اللوج
        return

    def _send(self, code: int, body: str, content_type: str) -> None:
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            self._send(200, "ok", "text/plain; charset=utf-8")
            return
        if path == "/api/status":
            store = Store(DB_PATH)
            with LOCK:
                status = dict(STATUS)
            body = json.dumps(
                {
                    "status": status,
                    "chat_linked": bool(known_chat_id(CFG, store)),
                    "products": [
                        {
                            "asin": r["asin"],
                            "title": r["title"],
                            "last_new_price": r["last_new_price"],
                            "lowest_new": r["lowest_new"],
                            "last_used_best": r["last_used_best"],
                            "target_price": r["target_price"],
                        }
                        for r in store.products()
                    ],
                },
                ensure_ascii=False,
            )
            self._send(200, body, "application/json; charset=utf-8")
            return
        store = Store(DB_PATH)
        self._send(200, page(CFG, store), "text/html; charset=utf-8")


def main() -> int:
    global CFG, DB_PATH
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    CFG = Config.from_env()
    DB_PATH = CFG.db_path

    store = Store(CFG.db_path)
    seed = os.getenv("ASINS", "").replace(";", ",")
    for asin in [part.strip().upper() for part in seed.split(",") if part.strip()]:
        store.add(asin)
    if seed.strip():
        log.info("منتجات من ASINS: %s", seed)

    notify = make_notify(CFG, store)
    threading.Thread(target=monitor_loop, args=(CFG, notify), daemon=True).start()
    threading.Thread(target=telegram_loop, args=(CFG, notify), daemon=True).start()

    public_url = os.getenv("RENDER_EXTERNAL_URL") or os.getenv("PUBLIC_URL") or ""
    if public_url:
        threading.Thread(target=keepalive_loop, args=(public_url,), daemon=True).start()
    else:
        log.info("مفيش RENDER_EXTERNAL_URL — keep-alive متعطل (طبيعي على اللابتوب)")

    port = int(os.getenv("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    log.info("الويب شغال على بورت %d", port)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
