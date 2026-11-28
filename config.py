from os import getenv
from pathlib import Path

from dotenv import load_dotenv

# ищем .env рядом с config.py, а не в текущей директории
load_dotenv(Path(__file__).parent / ".env")

BOT_TOKEN = getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN не задан в .env")

# интервал опроса цен (секунды)
PRICE_CHECK_INTERVAL = 10

# бесплатно: столько алертов "цена достигла уровня"
FREE_ALERT_LIMIT = 2
# премиум: общий потолок алертов (защита от злоупотреблений)
PREMIUM_ALERT_LIMIT = 100

# подписка в Telegram Stars (списывается раз в 30 дней)
PREMIUM_PRICE_STARS = 150  # подбери цену сам
SUBSCRIPTION_PERIOD = 30 * 24 * 60 * 60  # Telegram разрешает только 30 дней

# --- повторное "взведение" сработавшего алерта ---
# цена: цена должна отойти от порога минимум на 0.1%
REARM_HYSTERESIS = 0.001
# объём: на 2%
VOLUME_REARM_HYSTERESIS = 0.02
# фандинг: на 0.002 процентных пункта
FUNDING_REARM_ABS = 0.002
# алерт на %: изменение должно упасть ниже 80% от порога
PCT_REARM_RATIO = 0.2

# пауза между отправками уведомлений (сек), ~20 сообщений/сек при лимите Telegram ~30
SEND_DELAY = 0.05

# ---------- хостинг (Render) ----------
# путь к базе; на сервере с постоянным диском укажи, например, /var/data/alerts.db
DB_PATH = getenv("DB_PATH", "alerts.db")

# Render сам задаёт PORT для веб-сервисов и RENDER_EXTERNAL_URL с адресом сервиса.
# Локально эти переменные пустые, и веб-сервер/пинг не запускаются.
PORT = int(getenv("PORT") or 0)
RENDER_EXTERNAL_URL = (getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
# бесплатный сервис засыпает после 15 минут без входящих запросов — пингуем чаще
KEEPALIVE_INTERVAL = 600

# ваш Telegram id (узнать у @userinfobot): сюда приходят бэкапы базы и сообщения о сбоях
_admin = (getenv("ADMIN_ID") or "").strip()
ADMIN_ID = int(_admin) if _admin.lstrip("-").isdigit() else None
# как часто проверять, изменилась ли база (секунды); бэкап уходит только при изменениях,
# но в любом случае не реже раза в сутки
BACKUP_CHECK_INTERVAL = 1800
BACKUP_MAX_AGE = 24 * 60 * 60