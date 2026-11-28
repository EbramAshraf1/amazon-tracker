"""إعدادات المشروع. كل حاجة بتتقرأ من متغيرات البيئة أو ملف .env"""
import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: str = ".env") -> None:
    """قارئ .env بسيط بدون مكتبات زيادة."""
    p = Path(path)
    if not p.exists():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, default)).strip())
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(str(os.getenv(name, default)).strip())
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "y", "on")


@dataclass
class Config:
    telegram_token: str = ""
    telegram_chat_id: str = ""
    db_path: str = "./data/tracker.db"
    poll_interval: int = 120
    jitter: int = 25
    min_drop_pct: float = 0.5
    min_drop_abs: float = 5.0
    check_used: bool = True
    used_alert_pct: float = 70.0
    alert_cooldown: int = 21600
    low_window_hours: int = 24
    domain: str = "www.amazon.eg"
    lang: str = "en"
    timeout: int = 20
    max_backoff: int = 3600

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
            db_path=os.getenv("DB_PATH", "./data/tracker.db").strip(),
            poll_interval=max(30, _int("POLL_INTERVAL_SECONDS", 120)),
            jitter=max(0, _int("JITTER_SECONDS", 25)),
            min_drop_pct=max(0.0, _float("MIN_DROP_PCT", 0.5)),
            min_drop_abs=max(0.0, _float("MIN_DROP_ABS", 5.0)),
            check_used=_bool("CHECK_USED", True),
            used_alert_pct=max(0.0, _float("USED_ALERT_PCT", 70.0)),
            alert_cooldown=max(0, _int("ALERT_COOLDOWN_SECONDS", 21600)),
            low_window_hours=max(1, _int("LOW_WINDOW_HOURS", 24)),
            domain=os.getenv("AMAZON_DOMAIN", "www.amazon.eg").strip(),
            lang=os.getenv("AMAZON_LANG", "en").strip() or "en",
            timeout=max(5, _int("REQUEST_TIMEOUT", 20)),
            max_backoff=max(60, _int("MAX_BACKOFF_SECONDS", 3600)),
        )

    def product_url(self, asin: str) -> str:
        return f"https://{self.domain}/dp/{asin}"
