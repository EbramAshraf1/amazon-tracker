"""يبني صفحة HTML ثابتة من بيانات المسح (لـ GitHub Pages)."""
import html
import os
import time

CAT_ORDER = ("موبايلات", "إكسسوارات الموبايل")


def _egp(v):
    return f"{v:,.0f} ج.م"


def _card(r, domain):
    asin, title, cat, price, high, low, seen, prev, changed, image = r
    drop = None
    if prev and prev > price:
        drop = (prev - price) / prev * 100
        was = prev
    elif high and high > price:
        drop = (high - price) / high * 100
        was = high
    badge = f'<span class="b">-{drop:.0f}%</span>' if drop and drop >= 1 else ""
    old = f'<s>{_egp(was)}</s> ' if badge else ""
    img = f'<img loading="lazy" src="{html.escape(image)}" alt="">' if image else ""
    return (f'<a class="c" href="https://{domain}/dp/{asin}" target="_blank" rel="noopener">{badge}{img}'
            f'<div class="t">{html.escape((title or asin)[:110])}</div>'
            f'<div class="p">{old}<b>{_egp(price)}</b></div>'
            f'<div class="m">{html.escape(cat or "")}</div></a>')


def build(conn, domain="www.amazon.eg", out="docs/index.html"):
    rows = conn.execute("SELECT asin,title,category,price,high,low,seen_at,prev_price,changed_at,image FROM scan_items").fetchall()
    now = time.time()
    def pct(r):
        ref = r[7] if r[7] and r[7] > r[3] else (r[4] if r[4] and r[4] > r[3] else None)
        return (ref - r[3]) / ref if ref else 0
    drops = sorted([r for r in rows if pct(r) >= 0.01], key=lambda r: -pct(r))[:40]
    sections = []
    if drops:
        sections.append("<h2>🔥 أكتر حاجات نزل سعرها</h2><div class=g>" + "".join(_card(r, domain) for r in drops) + "</div>")
    else:
        sections.append("<p class=n>لسه مفيش نزول سعر اتسجل. بنقارن الأسعار كل شوية، وأول ما سعر ينزل هيظهر هنا.</p>")
    for cat in CAT_ORDER:
        items = sorted([r for r in rows if r[2] == cat], key=lambda r: r[3])
        if items:
            sections.append(f"<h2>{html.escape(cat)}</h2><div class=g>" + "".join(_card(r, domain) for r in items) + "</div>")
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now))
    page = f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>عروض أمازون مصر: موبايلات وإكسسوارات</title>
<style>body{{font-family:system-ui,Segoe UI,Tahoma,sans-serif;margin:0;background:#f4f5f7;color:#111}}
header{{background:#131921;color:#fff;padding:18px 16px}}header h1{{margin:0;font-size:20px}}header p{{margin:4px 0 0;color:#ccc;font-size:13px}}
main{{max-width:1100px;margin:auto;padding:12px}}h2{{margin:22px 4px 10px}}
.g{{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px}}
.c{{position:relative;background:#fff;border-radius:10px;padding:10px;text-decoration:none;color:inherit;display:flex;flex-direction:column;box-shadow:0 1px 3px #0002}}
.c img{{width:100%;height:130px;object-fit:contain}}.t{{font-size:12px;margin:8px 0;line-height:1.4;height:50px;overflow:hidden}}
.p b{{color:#b12704;font-size:16px}}.p s{{color:#777;font-size:12px}}.m{{font-size:11px;color:#777;margin-top:4px}}
.b{{position:absolute;top:8px;right:8px;background:#cc0c39;color:#fff;border-radius:6px;padding:2px 7px;font-size:12px;font-weight:700}}
.n{{background:#fff;padding:14px;border-radius:10px}}footer{{text-align:center;color:#777;font-size:12px;padding:20px}}</style></head>
<body><header><h1>عروض أمازون مصر: موبايلات وإكسسوارات</h1><p>آخر تحديث: {stamp} • الأسعار من قوايم الأكثر مبيعاً، والنسبة مقارنة بآخر سعر أو أعلى سعر اتسجل</p></header>
<main>{"".join(sections)}</main><footer>موقع غير رسمي ومش تابع لأمازون. اتأكد من السعر في صفحة المنتج.</footer></body></html>"""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    return len(rows)
