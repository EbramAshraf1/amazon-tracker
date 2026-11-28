"""مسح صفحات الأكثر مبيعاً في أمازون مصر (موبايلات واكسسواراتها) وتنبيه لما السعر ينزل."""
import html as htmlmod
import logging
import re
import sqlite3
import time

from bs4 import BeautifulSoup

import amazon as amz

log = logging.getLogger("tracker.scan")

CATEGORIES = {
    "موبايلات": "21832883031",
    "إكسسوارات الموبايل": "21832886031",
}
PAGES = (1, 2)
MIN_DROP_PCT = 10.0
MIN_DROP_ABS = 20.0
COOLDOWN = 24 * 3600
MAX_ALERTS = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS scan_items (
  asin TEXT PRIMARY KEY, title TEXT, category TEXT,
  price REAL, high REAL, low REAL, seen_at INTEGER, alerted_at INTEGER
);
"""
MIGRATIONS = ("prev_price REAL", "changed_at INTEGER", "image TEXT")


def parse_listing(page_html: str) -> list[dict]:
    soup = BeautifulSoup(page_html, "html.parser")
    items = []
    for node in soup.select("div[data-asin]"):
        asin = (node.get("data-asin") or "").strip().upper()
        if not asin:
            continue
        title_el = node.select_one("[class*=line-clamp]")
        price_el = node.select_one(".a-price .a-offscreen") or node.select_one("[class*=p13n-sc-price]")
        price = amz.parse_price(price_el.get_text(strip=True)) if price_el else None
        if price is None:
            continue
        img = node.select_one("img")
        image = (img.get("src") or "") if img else ""
        items.append({"image": image, "asin": asin, "title": title_el.get_text(strip=True) if title_el else asin, "price": price})
    return items


def fetch_all(client, cfg) -> tuple[list[dict], int]:
    found, blocked = {}, 0
    for cat, node in CATEGORIES.items():
        for pg in PAGES:
            url = f"https://{cfg.domain}/gp/bestsellers/electronics/{node}/?pg={pg}"
            page = None
            for attempt in range(3):
                try:
                    page = client._get(url)
                    break
                except amz.Blocked:
                    log.warning("محجوب (محاولة %d): %s", attempt + 1, url)
                    client.rotate_ua()
                    time.sleep(6 + attempt * 6)
                except amz.FetchError as exc:
                    log.warning("فشل: %s (%s)", url, exc)
                    break
            if page is None:
                blocked += 1
                continue
            for it in parse_listing(page):
                it["category"] = cat
                found.setdefault(it["asin"], it)
            time.sleep(2)
    return list(found.values()), blocked


def run(cfg, conn: sqlite3.Connection, client, notify) -> dict:
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(scan_items)")}
    for col in MIGRATIONS:
        if col.split()[0] not in have:
            conn.execute(f"ALTER TABLE scan_items ADD COLUMN {col}")
    items, blocked = fetch_all(client, cfg)
    now = int(time.time())
    drops = []
    for it in items:
        row = conn.execute("SELECT price, high, low, alerted_at FROM scan_items WHERE asin=?", (it["asin"],)).fetchone()
        p = it["price"]
        if row is None:
            conn.execute("INSERT INTO scan_items (asin,title,category,price,high,low,seen_at,image) VALUES (?,?,?,?,?,?,?,?)",
                         (it["asin"], it["title"], it["category"], p, p, p, now, it.get("image")))
            continue
        old, high, low, alerted = row
        drop = old - p
        if drop >= MIN_DROP_ABS and drop / old * 100 >= MIN_DROP_PCT and (not alerted or now - alerted > COOLDOWN):
            drops.append((drop / old, it, old))
            alerted = now
        if abs(p - old) > 0.005:
            conn.execute("UPDATE scan_items SET prev_price=?, changed_at=? WHERE asin=?", (old, now, it["asin"]))
        conn.execute("UPDATE scan_items SET title=?, category=?, price=?, high=?, low=?, seen_at=?, alerted_at=?, image=? WHERE asin=?",
                     (it["title"], it["category"], p, max(high or p, p), min(low or p, p), now, alerted, it.get("image"), it["asin"]))
    conn.commit()
    drops.sort(key=lambda d: -d[0])
    for frac, it, old in drops[:MAX_ALERTS]:
        title = htmlmod.escape(it["title"][:90])
        notify(f"📉 نزل السعر {frac*100:.0f}%\n{title}\n"
               f"كان {old:,.0f} ج.م ← دلوقتي {it['price']:,.0f} ج.م\n"
               f"({it['category']})\nhttps://{cfg.domain}/dp/{it['asin']}")
    return {"scanned": len(items), "blocked_pages": blocked, "alerts": min(len(drops), MAX_ALERTS)}
