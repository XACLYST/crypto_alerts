import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from backup import backup_loop, restore_on_startup, send_backup
from config import ADMIN_ID, BOT_TOKEN, KEEPALIVE_INTERVAL, PORT, RENDER_EXTERNAL_URL
from handlers import router
from keepalive import self_ping_loop, start_web_server
from monitor import monitor_prices
from storage import init_db

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def setup_commands(bot: Bot) -> None:
    """Меню команд рядом с полем ввода в Telegram."""
    await bot.set_my_commands([
        BotCommand(command="alert", description="Создать алерт: /alert BTC > 70000"),
        BotCommand(command="stock", description="Акции: /stock AAPL > 200"),
        BotCommand(command="alerts", description="Мои алерты"),
        BotCommand(command="premium", description="Премиум-подписка"),
        BotCommand(command="help", description="Как пользоваться"),
        BotCommand(command="start", description="Запуск и меню"),
    ])


async def main() -> None:
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    # 1. Веб-сервер поднимаем первым: Render ждёт открытый порт.
    runner = await start_web_server(PORT) if PORT else None

    # 2. База: создаём таблицы, затем (если пусто) восстанавливаем из бэкапа в Telegram.
    await init_db()
    logger.info("База данных инициализирована")
    await restore_on_startup(bot)

    try:
        await setup_commands(bot)
    except Exception:
        logger.exception("Не удалось установить меню команд")

    background = [asyncio.create_task(monitor_prices(bot))]
    if PORT and RENDER_EXTERNAL_URL:
        background.append(asyncio.create_task(self_ping_loop(RENDER_EXTERNAL_URL, KEEPALIVE_INTERVAL)))
    if ADMIN_ID is not None:
        background.append(asyncio.create_task(backup_loop(bot)))

    try:
        print("Starting bot...")
        await dp.start_polling(bot)
    finally:
        for task in background:
            task.cancel()
        # последний бэкап перед остановкой (Render шлёт SIGTERM при каждом деплое)
        try:
            await asyncio.wait_for(send_backup(bot, "остановка"), timeout=20)
        except Exception:
            logger.warning("Не успели сделать бэкап при остановке")
        if runner:
            await runner.cleanup()
        await bot.session.close()
        print("Bot stopped")


if __name__ == "__main__":
    asyncio.run(main())