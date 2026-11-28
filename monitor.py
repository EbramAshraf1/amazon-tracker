"""حلقة المراقبة: فحص الأسعار وبناء التنبيهات."""
import html
import logging
import random
import time

import amazon as amz

log = logging.getLogger("tracker")


def money(value: float | None) -> str:
    if value is None:
        return "-"
    if abs(value - round(value)) < 0.005:
        return f"{value:,.0f} ج.م"
    return f"{value:,.2f} ج.م"


def pct_change(old: float, new: float) -> str:
    if not old:
        return ""
    return f"{(new - old) / old * 100:+.1f}%"


def check_product(cfg, store, client, row, notify) -> dict:
    """فحص منتج واحد: سعر الجديد + عروض البائعين التانيين والمستعمل."""
    asin = row["asin"]
    result = {"asin": asin, "checked": False, "alerts": 0}
    data = client.product(asin)
    result["checked"] = True

    title = data.get("title") or row["title"] or asin
    fields = {"last_checked": int(time.time()), "last_error": None}
    if data.get("title") and data["title"] != row["title"]:
        fields["title"] = data["title"]

    price = data.get("price")
    prev_new = row["last_new_price"]
    lowest_before = store.lowest_before(asin, "new", int(time.time()) - cfg.low_window_hours * 3600)
    overall_low = row["lowest_new"]

    if price is not None:
        store.record(asin, "new", price, currency="EGP", condition="جديد")
        reasons = []
        threshold = max(cfg.min_drop_abs, (prev_new or 0.0) * cfg.min_drop_pct / 100.0)
        drop_ok = prev_new is not None and (prev_new - price) >= threshold and price < prev_new
        target = row["target_price"]
        if target is not None and price <= target and (prev_new is None or prev_new > target):
            reasons.append("target")
        if lowest_before is not None and price < lowest_before - 0.005 and drop_ok:
            reasons.append("low")
        if drop_ok:
            reasons.append("drop")
        fields["last_new_price"] = price
        fields["lowest_new"] = price if overall_low is None else min(overall_low, price)

        if reasons:
            kind = reasons[0]
            if store.alert_recent(asin, kind, price, cfg.alert_cooldown):
                log.info("%s: تنبيه %s اتكرر، مش هيتعاد", asin, kind)
            else:
                notify(build_new_message(cfg, asin, title, price, prev_new, lowest_before, reasons, target))
                store.log_alert(asin, kind, price, ",".join(reasons))
                result["alerts"] += 1
                log.info("%s: تنبيه سعر %s عند %s", asin, kind, price)
    else:
        fields["last_error"] = "السعر مش ظاهر في الصفحة"
        log.warning("%s: مش لاقي سعر في الصفحة (المنتج ممكن يكون مش متاح أو الشكل اتغير)", asin)

    store.update(asin, **fields)

    # ---------- عروض البائعين التانيين + المستعمل ----------
    if cfg.check_used:
        offers = data.get("offers") or []
        used = [o for o in offers if amz.is_used_condition(o["condition"])]
        others = [o for o in offers if not amz.is_used_condition(o["condition"])]

        if used:
            best = used[0]
            prev = row["last_used_best"]
            should_alert = False
            if prev is not None:
                should_alert = (prev - best["price"]) >= max(cfg.min_drop_abs, prev * cfg.min_drop_pct / 100.0)
            elif price is not None and cfg.used_alert_pct > 0:
                should_alert = best["price"] <= price * cfg.used_alert_pct / 100.0
            store.record(asin, "used", best["price"], currency="EGP", condition=best["condition"])
            low_used = row["lowest_used"]
            store.update(asin,
                         last_used_best=best["price"],
                         lowest_used=best["price"] if low_used is None else min(low_used, best["price"]))
            if should_alert and not store.alert_recent(asin, "used", best["price"], cfg.alert_cooldown):
                notify(build_offer_message(cfg, asin, title, best, price, prev, used=True))
                store.log_alert(asin, "used", best["price"], "used")
                result["alerts"] += 1
                log.info("%s: تنبيه مستعمل عند %s", asin, best["price"])

        if others:
            best = others[0]
            prev = row["last_offer_best"]
            should_alert = False
            if price is not None and best["price"] < price - max(cfg.min_drop_abs, price * cfg.min_drop_pct / 100.0):
                should_alert = prev is None or best["price"] < prev - 0.005
            elif prev is not None:
                should_alert = (prev - best["price"]) >= max(cfg.min_drop_abs, prev * cfg.min_drop_pct / 100.0)
            store.record(asin, "offer", best["price"], currency="EGP", condition=best["condition"])
            low_offer = row["lowest_offer"]
            store.update(asin,
                         last_offer_best=best["price"],
                         lowest_offer=best["price"] if low_offer is None else min(low_offer, best["price"]))
            if should_alert and not store.alert_recent(asin, "offer", best["price"], cfg.alert_cooldown):
                notify(build_offer_message(cfg, asin, title, best, price, prev, used=False))
                store.log_alert(asin, "offer", best["price"], "offer")
                result["alerts"] += 1
                log.info("%s: تنبيه عرض من بائع تاني عند %s", asin, best["price"])

    return result


def build_new_message(cfg, asin, title, price, prev, lowest_before, reasons, target=None) -> str:
    heads = {"target": "🎯 وصل لسعرك", "low": "🥇 أقل سعر تاريخي", "drop": "🔻 السعر نزل"}
    lines = [f"<b>{heads[reasons[0]]}</b>", f"📦 {html.escape(title)}"]
    if prev is not None:
        lines.append(f"السعر: <b>{money(price)}</b> — كان {money(prev)} ({pct_change(prev, price)})")
    else:
        lines.append(f"السعر: <b>{money(price)}</b>")
    if "low" in reasons and lowest_before is not None:
        lines.append(f"أقل سعر قبل كده: {money(lowest_before)} (آخر {cfg.low_window_hours} ساعة)")
    if "target" in reasons and target is not None:
        lines.append(f"السعر اللي حددته: {money(target)}")
    lines.append(f'<a href="{cfg.product_url(asin)}">افتح المنتج على أمازون</a>')
    lines.append(f"<code>{asin}</code>")
    return "\n".join(lines)


def build_offer_message(cfg, asin, title, offer, new_price, prev, used: bool) -> str:
    head = "♻️ <b>عرض مستعمل أرخص</b>" if used else "🏷️ <b>عرض من بائع تاني أرخص</b>"
    lines = [head, f"📦 {html.escape(title)}"]
    condition = offer.get("condition") or ("مستعمل" if used else "جديد")
    count = offer.get("count")
    label = f"{condition} ({count} عرض)" if count else condition
    lines.append(f"الحالة: {html.escape(str(label))}")
    if new_price:
        ratio = offer["price"] / new_price * 100
        lines.append(f"السعر: <b>{money(offer['price'])}</b> — سعر أمازون {money(new_price)} ({ratio:.0f}%)")
    else:
        lines.append(f"السعر: <b>{money(offer['price'])}</b>")
    if prev is not None and offer["price"] < prev:
        lines.append(f"كان {money(prev)} قبل كده")
    lines.append(f'<a href="{cfg.product_url(asin)}">افتح المنتج على أمازون</a>')
    lines.append(f"<code>{asin}</code>")
    return "\n".join(lines)


def run_once(cfg, store, client, notify) -> dict:
    rows = store.products()
    stats = {"products": len(rows), "checked": 0, "alerts": 0, "blocks": 0, "errors": 0}
    if not rows:
        log.warning("مفيش منتجات مضافة. ضيف بـ: python run.py add ASIN")
        return stats
    for index, row in enumerate(rows):
        try:
            res = check_product(cfg, store, client, row, notify)
            stats["checked"] += 1
            stats["alerts"] += res["alerts"]
        except amz.Blocked as exc:
            stats["blocks"] += 1
            log.warning("أمازون حجبت الطلب: %s", exc)
            client.rotate_ua()
            break
        except amz.FetchError as exc:
            stats["errors"] += 1
            store.update(row["asin"], last_error=str(exc)[:300], last_checked=int(time.time()))
            log.warning("%s: خطأ في الطلب: %s", row["asin"], exc)
        except Exception:  # noqa: BLE001
            stats["errors"] += 1
            log.exception("%s: خطأ غير متوقع", row["asin"])
        if index < len(rows) - 1:
            time.sleep(random.uniform(3, 9))
    return stats


def run_forever(cfg, store, client, notify) -> None:
    log.info("بدأت المراقبة: فحص كل ~%d ثانية، تنبيهات على تليجرام", cfg.poll_interval)
    blocked_streak = 0
    while True:
        started = time.time()
        try:
            stats = run_once(cfg, store, client, notify)
        except KeyboardInterrupt:
            raise
        except Exception:  # noqa: BLE001
            log.exception("الدورة فشلت بالكامل")
            stats = {"blocks": 0}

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

        try:
            time.sleep(delay)
        except KeyboardInterrupt:
            log.info("اتوقفت يدويًا")
            return
