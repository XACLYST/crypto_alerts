"""Мини-веб-сервер и самопинг, чтобы бесплатный веб-сервис Render не засыпал.

Render усыпляет бесплатный сервис после 15 минут без ВХОДЯЩИХ запросов, а бот
работает через polling (только исходящие запросы). Поэтому:
  * сервер отвечает на / и /health (его же использует проверка здоровья Render);
  * если известен публичный адрес, бот раз в 10 минут сам обращается к нему.
Самопинг работает, пока сервис бодрствует. Разбудить уже уснувший сервис он не
может — для этого нужен внешний пингер (см. инструкцию по деплою).
"""
import asyncio
import logging

import aiohttp
from aiohttp import web

logger = logging.getLogger(__name__)


async def _health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


async def start_web_server(port: int) -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/", _health)
    app.router.add_get("/health", _health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    logger.info("Веб-сервер для проверки здоровья запущен на порту %s", port)
    return runner


async def self_ping_loop(base_url: str, interval: float) -> None:
    url = f"{base_url}/health"
    timeout = aiohttp.ClientTimeout(total=20)
    logger.info("Самопинг включён: %s каждые %s сек", url, interval)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        while True:
            await asyncio.sleep(interval)
            try:
                async with session.get(url) as resp:
                    logger.debug("Самопинг: %s", resp.status)
            except Exception as e:
                logger.warning("Самопинг не удался: %s", e)