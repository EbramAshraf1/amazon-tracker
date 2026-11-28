"""سحب وقراءة صفحات أمازون: سعر الجديد + ملخص عروض البائعين التانيين والمستعمل."""
import logging
import random
import re

import requests
from bs4 import BeautifulSoup

log = logging.getLogger("tracker.amazon")

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

BLOCK_MARKERS = (
    "api-services-support@amazon.com",
    "enter the characters you see below",
    "type the characters you see",
    "sorry, we just need to make sure you're not a robot",
    "to discuss automated access to amazon data",
    "robot check",
)

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]

TITLE_SELECTORS = ("#productTitle", "h1#title", "#title", "h1.a-size-large")
PRICE_SELECTORS = (
    "#corePriceDisplay_desktop_feature_div span.priceToPay span.a-offscreen",
    "#corePriceDisplay_desktop_feature_div .a-price .a-offscreen",
    "#corePrice_feature_div .a-price .a-offscreen",
    "#corePrice_feature_div span.a-offscreen",
    "span.priceToPay span.a-offscreen",
    "#priceblock_dealprice",
    "#priceblock_ourprice",
    "#priceblock_saleprice",
    "#tp_price_block_total_price_ww span.a-offscreen",
    "#buybox .a-price .a-offscreen",
    "#desktop_buybox .a-price .a-offscreen",
    "#newBuyBoxPrice",
)
LIST_PRICE_SELECTORS = (
    "#corePriceDisplay_desktop_feature_div span.a-price.a-text-price span.a-offscreen",
    "#listPrice",
    "span.basisPrice span.a-offscreen",
)

# "New (2) from EGP 799.00" / "Used (3) from" / "مستعمل (2) من"
OFFER_RE = re.compile(r"(New|Used|Renewed|Collectible|جديد|مستعمل|مجدد)\s*\((\d+)\)\s*(?:from|من)", re.I)
PRICE_IN_TEXT_RE = re.compile(r"(?:EGP|ج\.م)\s*\.?\s*([\d٠-٩,٬٫]+(?:[.٫][\d٠-٩]+)?)", re.I)

USED_WORDS = ("used", "مستعمل", "renewed", "مجدد", "collectible", "open box", "مفتوح")


class Blocked(Exception):
    """أمازون ردّت بصفحة كابتشا أو حجب."""


class FetchError(Exception):
    """مشكلة مؤقتة في الطلب (404، 500، إلخ)."""


def parse_price(text) -> float | None:
    """يقرأ السعر من نص زي 'EGP 42,999.00' أو '‏٤٢٬٩٩٩٫٠٠ ج.م.'"""
    if text is None:
        return None
    t = str(text).translate(AR_DIGITS)
    t = t.replace("\u066c", "").replace("\u066b", ".")
    t = t.replace(",", "").replace("\u00a0", " ").replace("\u200f", "")
    m = re.search(r"(\d+(?:\.\d{1,2})?)", t)
    if not m:
        return None
    try:
        value = float(m.group(1))
    except ValueError:
        return None
    return value if value > 0 else None


def looks_blocked(html: str) -> bool:
    low = (html or "").lower()
    return any(marker in low for marker in BLOCK_MARKERS)


def is_used_condition(condition: str) -> bool:
    low = (condition or "").lower()
    return any(word in low for word in USED_WORDS)


def _first_text(node, selectors):
    for sel in selectors:
        el = node.select_one(sel)
        if el is not None:
            text = el.get_text(" ", strip=True)
            if text:
                return text
    return ""


def parse_product_html(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    title = _first_text(soup, TITLE_SELECTORS)
    if not title:
        meta = soup.select_one("meta[property='og:title']")
        if meta is not None:
            title = meta.get("content", "") or ""
    title = re.sub(r"\s+", " ", title).strip()
    title = re.sub(r"^Amazon\.eg\s*[:|]\s*", "", title)

    price = None
    for sel in PRICE_SELECTORS:
        el = soup.select_one(sel)
        if el is not None:
            price = parse_price(el.get_text(" ", strip=True))
            if price:
                break

    list_price = None
    for sel in LIST_PRICE_SELECTORS:
        el = soup.select_one(sel)
        if el is not None:
            list_price = parse_price(el.get_text(" ", strip=True))
            if list_price:
                break

    availability = _first_text(soup, ("#availability span", "#availability", "#outOfStock"))
    in_stock = True
    low_av = availability.lower()
    if any(word in low_av for word in ("currently unavailable", "غير متوفر", "out of stock", "مش متوفر")):
        in_stock = False
    if soup.select_one("#outOfStock") is not None:
        in_stock = False

    return {
        "title": title,
        "price": price,
        "list_price": list_price,
        "availability": availability,
        "in_stock": in_stock,
    }


def parse_offers(html: str) -> list[dict]:
    """ملخص عروض البائعين التانيين والمستعمل من صفحة المنتج.

    أمازون مصر بتعرض الملخص ده في #aod-ingress-link (زي 'New (2) from EGP 799.00')
    وبيبقى فيه ساعات 'Used (3) from EGP X' في صفحة المنتج نفسها.
    """
    soup = BeautifulSoup(html, "lxml")
    offers, seen = [], set()

    def add(condition: str, count: int, price: float | None):
        if not price:
            return
        key = (condition.strip().lower(), round(price, 2))
        if key in seen:
            return
        seen.add(key)
        offers.append({"condition": condition.strip(), "count": count, "price": price})

    for el in soup.select("#aod-ingress-link, #buybox-see-all-buying-choices, a[href*='offer-listing']"):
        text = el.get_text(" ", strip=True)
        match = OFFER_RE.search(text)
        if not match:
            continue
        price = None
        off = el.select_one("span.a-offscreen")
        if off is not None:
            price = parse_price(off.get_text(" ", strip=True))
        if price is None:
            pm = PRICE_IN_TEXT_RE.search(text)
            if pm:
                price = parse_price(pm.group(1))
        add(match.group(1), int(match.group(2)), price)

    # احتياطي: أي سطر فيه "Used (N) from" أو "مستعمل (N) من" في نص الصفحة
    page_text = soup.get_text(" ", strip=True)
    for match in OFFER_RE.finditer(page_text):
        if not is_used_condition(match.group(1)):
            continue
        tail = page_text[match.end():match.end() + 120]
        pm = PRICE_IN_TEXT_RE.search(tail)
        add(match.group(1), int(match.group(2)), parse_price(pm.group(1)) if pm else None)

    offers.sort(key=lambda o: o["price"])
    return offers


class AmazonClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.session = requests.Session()
        self.session.headers.update(self._headers())
        self._warmed = False

    def _headers(self) -> dict:
        lang = "en-EG,en;q=0.9,ar;q=0.7" if self.cfg.lang == "en" else "ar-EG,ar;q=0.9,en;q=0.7"
        return {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": lang,
            "Accept-Encoding": "gzip, deflate",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }

    def rotate_ua(self) -> None:
        self.session.headers["User-Agent"] = random.choice(USER_AGENTS)

    def warm_up(self) -> None:
        if self._warmed:
            return
        try:
            self.session.get(f"https://{self.cfg.domain}/", timeout=self.cfg.timeout)
        except requests.RequestException as exc:
            log.debug("warm up فشل: %s", exc)
        self._warmed = True

    def _get(self, url: str, params: dict | None = None, referer: str | None = None) -> str:
        self.warm_up()
        headers = {"Referer": referer} if referer else {}
        try:
            resp = self.session.get(url, params=params, headers=headers, timeout=self.cfg.timeout)
        except requests.RequestException as exc:
            raise FetchError(str(exc)) from exc
        if resp.status_code in (429, 503):
            raise Blocked(f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise FetchError(f"HTTP {resp.status_code}")
        if looks_blocked(resp.text):
            raise Blocked("صفحة كابتشا")
        return resp.text

    def product_html(self, asin: str) -> str:
        return self._get(f"https://{self.cfg.domain}/{self.cfg.lang}/dp/{asin}")

    def product(self, asin: str) -> dict:
        """سحب صفحة المنتج مرة واحدة واستخراج السعر والعروض منها."""
        html = self.product_html(asin)
        data = parse_product_html(html)
        data["offers"] = parse_offers(html)
        data["asin"] = asin
        data["url"] = self.cfg.product_url(asin)
        return data
