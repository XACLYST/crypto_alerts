"""Сохранение базы в Telegram — страховка от стирания диска на бесплатном Render.

Схема:
  * бот присылает админу файл базы в личный чат и ЗАКРЕПЛЯЕТ его;
  * при старте с пустой базой бот сам берёт закреплённый файл и восстанавливает данные;
  * если закреплённого файла нет, просит админа прислать бэкап документом.

Бэкап уходит: при изменениях (раз в BACKUP_CHECK_INTERVAL), после каждого платежа,
при остановке сервиса и командой /backup.
"""
import asyncio
import io
import logging
import os
import sqlite3
import tempfile
import time
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.types import BufferedInputFile

import storage
from config import ADMIN_ID, BACKUP_CHECK_INTERVAL, BACKUP_MAX_AGE

logger = logging.getLogger(__name__)

_lock = asyncio.Lock()
_last_signature: tuple | None = None
_last_sent = 0.0
# True, если база была пуста при старте и восстановить её не удалось:
# тогда автоматические бэкапы НЕ закрепляются, чтобы не затереть старый хороший файл
_restore_pending = False
_tasks: set[asyncio.Task] = set()


# ---------- работа с файлом базы (синхронно, вызывается через to_thread) ----------

def _db_empty_sync() -> bool:
    path = storage.DB_PATH
    if not os.path.exists(path):
        return True
    try:
        conn = sqlite3.connect(path)
        try:
            total = sum(
                conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("alerts", "users", "payments")
            )
        finally:
            conn.close()
        return total == 0
    except sqlite3.Error:
        return True


def _snapshot_sync() -> bytes:
    """Согласованная копия базы (учитывает данные, ещё не слитые из WAL)."""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(storage.DB_PATH)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        os.remove(tmp)


def _install_sync(data: bytes) -> tuple[bool, str]:
    folder = os.path.dirname(os.path.abspath(storage.DB_PATH))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".db", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            conn = sqlite3.connect(tmp)
            try:
                if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    return False, "файл повреждён"
                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'")}
                if not {"alerts", "users"} <= tables:
                    return False, "это не база бота"
                n_alerts = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
                n_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error:
            return False, "это не база SQLite"

        for suffix in ("-wal", "-shm"):  # хвосты старой базы мешали бы новой
            try:
                os.remove(storage.DB_PATH + suffix)
            except FileNotFoundError:
                pass
        os.replace(tmp, storage.DB_PATH)
        tmp = None
        return True, f"алертов: {n_alerts}, премиум-записей: {n_users}"
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


def _signature() -> tuple:
    sig = []
    for suffix in ("", "-wal"):
        try:
            st = os.stat(storage.DB_PATH + suffix)
            sig.append((st.st_mtime_ns, st.st_size))
        except FileNotFoundError:
            sig.append(None)
    return tuple(sig)


# ---------- отправка и восстановление ----------

async def send_backup(bot: Bot, reason: str, *, manual: bool = False) -> bool:
    """Шлёт файл базы админу. Пустую базу автоматически не отправляем (manual=True — можно)."""
    global _last_signature, _last_sent, _restore_pending
    if ADMIN_ID is None:
        return False
    async with _lock:
        try:
            if not manual and await asyncio.to_thread(_db_empty_sync):
                return False
            data = await asyncio.to_thread(_snapshot_sync)
            name = f"alerts-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.db"
            pin = manual or not _restore_pending
            caption = f"💾 Бэкап базы ({reason})" + ("" if pin else " — не закреплён: жду восстановления")
            msg = await bot.send_document(
                ADMIN_ID, BufferedInputFile(data, filename=name),
                caption=caption, disable_notification=True,
            )
            if pin:
                try:
                    await bot.unpin_all_chat_messages(ADMIN_ID)
                    await bot.pin_chat_message(ADMIN_ID, msg.message_id, disable_notification=True)
                except Exception:
                    logger.warning("Не удалось закрепить бэкап", exc_info=True)
                if manual:
                    _restore_pending = False
            _last_signature, _last_sent = _signature(), time.time()
            return True
        except Exception:
            logger.exception("Не удалось отправить бэкап")
            return False


def schedule_backup(bot: Bot, reason: str) -> None:
    """Запускает бэкап в фоне (например, сразу после платежа)."""
    if ADMIN_ID is None:
        return
    task = asyncio.create_task(send_backup(bot, reason))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def install_backup(data: bytes) -> tuple[bool, str]:
    """Проверяет присланный файл и подменяет им текущую базу."""
    global _restore_pending
    ok, info = await asyncio.to_thread(_install_sync, data)
    if ok:
        await storage.init_db()  # докатываем миграции, если бэкап от старой версии
        _restore_pending = False
    return ok, info


async def restore_on_startup(bot: Bot) -> None:
    """Если база пуста — пробуем взять закреплённый бэкап из чата с админом."""
    global _restore_pending
    if ADMIN_ID is None or not await asyncio.to_thread(_db_empty_sync):
        return

    pinned = None
    try:
        chat = await bot.get_chat(ADMIN_ID)
        pinned = getattr(chat, "pinned_message", None)
    except Exception:
        logger.warning("Не удалось получить закреплённое сообщение", exc_info=True)

    doc = getattr(pinned, "document", None)
    if doc and (doc.file_name or "").lower().endswith(".db"):
        try:
            buf = io.BytesIO()
            await bot.download(doc, destination=buf)
            ok, info = await install_backup(buf.getvalue())
        except Exception:
            logger.exception("Ошибка восстановления из закреплённого бэкапа")
            ok, info = False, "ошибка при скачивании"
        if ok:
            await _notify(bot, f"♻️ База восстановлена из закреплённого бэкапа ({info}).")
            return
        logger.warning("Закреплённый бэкап не подошёл: %s", info)

    _restore_pending = True
    await _notify(
        bot,
        "⚠️ База пуста, закреплённого бэкапа я не нашёл.\n"
        "• Если это уже не первый запуск — пришли сюда файл бэкапа (alerts-….db) "
        "документом, и я восстановлю данные.\n"
        "• Если это первый запуск — ничего не делай; когда появятся данные, отправь /backup.",
    )


async def _notify(bot: Bot, text: str) -> None:
    try:
        await bot.send_message(ADMIN_ID, text)
    except Exception:
        logger.warning("Не удалось написать админу (он нажимал /start у бота?)", exc_info=True)


async def backup_loop(bot: Bot) -> None:
    """Периодически шлёт бэкап, если база изменилась (или давно не слали)."""
    if ADMIN_ID is None:
        return
    logger.info("Автобэкап включён (проверка каждые %s сек)", BACKUP_CHECK_INTERVAL)
    while True:
        await asyncio.sleep(BACKUP_CHECK_INTERVAL)
        try:
            changed = _signature() != _last_signature
            stale = time.time() - _last_sent > BACKUP_MAX_AGE  # заодно «освежает» закреп
            if changed or stale:
                await send_backup(bot, "по расписанию")
        except Exception:
            logger.exception("Ошибка в автобэкапе")