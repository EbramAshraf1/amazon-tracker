"""تخزين SQLite: المنتجات، تاريخ الأسعار، التنبيهات."""
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    asin TEXT PRIMARY KEY,
    title TEXT,
    url TEXT,
    target_price REAL,
    active INTEGER NOT NULL DEFAULT 1,
    added_at INTEGER NOT NULL,
    last_checked INTEGER,
    last_new_price REAL,
    last_used_best REAL,
    last_offer_best REAL,
    lowest_new REAL,
    lowest_used REAL,
    lowest_offer REAL,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asin TEXT NOT NULL,
    kind TEXT NOT NULL,
    price REAL NOT NULL,
    currency TEXT,
    seller TEXT,
    condition TEXT,
    ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history ON price_history(asin, kind, ts);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asin TEXT NOT NULL,
    kind TEXT NOT NULL,
    price REAL,
    reason TEXT,
    ts INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS state (
    k TEXT PRIMARY KEY,
    v TEXT
);
"""


class Store:
    def __init__(self, path: str):
        folder = os.path.dirname(os.path.abspath(path))
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=8000")
        except sqlite3.Error:
            pass
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """يضيف الأعمدة الجديدة لقواعد بيانات قديمة."""
        cols = {row[1] for row in self.conn.execute("PRAGMA table_info(products)")}
        for name in ("last_offer_best", "lowest_offer"):
            if name not in cols:
                self.conn.execute(f"ALTER TABLE products ADD COLUMN {name} REAL")

    # ---------- products ----------
    def add(self, asin: str, target: float | None = None, title: str | None = None) -> None:
        asin = asin.strip().upper()
        now = int(time.time())
        self.conn.execute(
            """INSERT INTO products (asin, target_price, title, url, added_at, active)
               VALUES (?, ?, ?, ?, ?, 1)
               ON CONFLICT(asin) DO UPDATE SET
                 target_price = COALESCE(excluded.target_price, products.target_price),
                 active = 1""",
            (asin, target, title, f"https://www.amazon.eg/dp/{asin}", now),
        )
        self.conn.commit()

    def remove(self, asin: str) -> None:
        self.conn.execute("UPDATE products SET active = 0 WHERE asin = ?", (asin.strip().upper(),))
        self.conn.commit()

    def set_target(self, asin: str, target: float | None) -> None:
        self.conn.execute("UPDATE products SET target_price = ? WHERE asin = ?", (target, asin.strip().upper()))
        self.conn.commit()

    def products(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM products WHERE active = 1 ORDER BY added_at"))

    def get(self, asin: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM products WHERE asin = ?", (asin.strip().upper(),)).fetchone()

    def update(self, asin: str, **fields) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE products SET {cols} WHERE asin = ?", (*fields.values(), asin))
        self.conn.commit()

    # ---------- history ----------
    def record(self, asin: str, kind: str, price: float, currency: str | None = None,
               seller: str | None = None, condition: str | None = None) -> bool:
        """يسجل سعر جديد بس لو اتغير عن آخر سعر مسجل. بيرجع True لو اتسجل."""
        last = self.conn.execute(
            "SELECT price FROM price_history WHERE asin = ? AND kind = ? ORDER BY ts DESC, id DESC LIMIT 1",
            (asin, kind),
        ).fetchone()
        if last is not None and abs(last["price"] - price) < 0.005:
            return False
        self.conn.execute(
            "INSERT INTO price_history (asin, kind, price, currency, seller, condition, ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (asin, kind, price, currency, seller, condition, int(time.time())),
        )
        self.conn.commit()
        return True

    def last_record(self, asin: str, kind: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT price, ts FROM price_history WHERE asin = ? AND kind = ? ORDER BY ts DESC, id DESC LIMIT 1",
            (asin, kind),
        ).fetchone()

    def lowest(self, asin: str, kind: str) -> float | None:
        row = self.conn.execute(
            "SELECT MIN(price) AS p FROM price_history WHERE asin = ? AND kind = ?", (asin, kind)
        ).fetchone()
        return row["p"] if row and row["p"] is not None else None

    def lowest_before(self, asin: str, kind: str, before_ts: int) -> float | None:
        """أقل سعر مسجل قبل وقت معين (للمقارنة بأقل سعر تاريخي حقيقي)."""
        row = self.conn.execute(
            "SELECT MIN(price) AS p FROM price_history WHERE asin = ? AND kind = ? AND ts < ?",
            (asin, kind, before_ts),
        ).fetchone()
        return row["p"] if row and row["p"] is not None else None

    def history(self, asin: str, limit: int = 30) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "SELECT * FROM price_history WHERE asin = ? ORDER BY ts DESC, id DESC LIMIT ?",
            (asin.strip().upper(), limit),
        ))

    # ---------- alerts ----------
    def alert_recent(self, asin: str, kind: str, price: float, window: int) -> bool:
        if window <= 0:
            return False
        row = self.conn.execute(
            """SELECT 1 FROM alerts
               WHERE asin = ? AND kind = ? AND ABS(price - ?) < 0.005 AND ts > ?
               LIMIT 1""",
            (asin, kind, price, int(time.time()) - window),
        ).fetchone()
        return row is not None

    def log_alert(self, asin: str, kind: str, price: float | None, reason: str) -> None:
        self.conn.execute(
            "INSERT INTO alerts (asin, kind, price, reason, ts) VALUES (?, ?, ?, ?, ?)",
            (asin, kind, price, reason, int(time.time())),
        )
        self.conn.commit()

    # ---------- state ----------
    def state_get(self, key: str) -> str | None:
        row = self.conn.execute("SELECT v FROM state WHERE k = ?", (key,)).fetchone()
        return row["v"] if row else None

    def state_set(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO state (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
            (key, value),
        )
        self.conn.commit()
