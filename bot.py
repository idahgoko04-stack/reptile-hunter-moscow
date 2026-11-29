import argparse
import asyncio
import html
import logging
import aiohttp

from config import Config
from notifier import AlarmEngine
from scrapers import MultiSourceScraper
from storage import Listing, Storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("reptile_hunter")


class ReptileHunterBot:
    def __init__(self, config: Config, alert_on_first_scan: bool = False):
        self.cfg = config
        self.storage = Storage(config.db_path)
        self.scraper = MultiSourceScraper(config)
        self.alarm = AlarmEngine(config, self.storage)
        self.alert_on_first_scan = alert_on_first_scan
        self._running = True
        self._tg_offset = 0
        self.last_found_listings: list[Listing] = []

    async def _answer_callback(self, callback_id: str, text: str) -> None:
        if not self.cfg.tg_bot_token:
            return
        url = f"https://api.telegram.org/bot{self.cfg.tg_bot_token}/answerCallbackQuery"
        payload = {"callback_query_id": callback_id, "text": text, "show_alert": False}
        try:
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False)) as session:
                await session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=8))
        except Exception:
            pass

    async def telegram_listener_loop(self) -> None:
        """Слушает нажатия кнопки «ОСТАНОВИТЬ» и команды /start, /stop, /test, /status в Telegram."""
        if not self.cfg.tg_bot_token:
            logger.warning("TG_BOT_TOKEN не задан в .env — отправка сообщений в Telegram ожидает настройки токена.")
            return

        logger.info("Запущен слушатель команд и кнопок Telegram...")
        base_url = f"https://api.telegram.org/bot{self.cfg.tg_bot_token}/getUpdates"

        while self._running:
            try:
                params = {"offset": self._tg_offset, "timeout": 20}
                async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False)) as session:
                    async with session.get(
                        base_url, params=params, timeout=aiohttp.ClientTimeout(total=30)
                    ) as resp:
                        if resp.status != 200:
                            await asyncio.sleep(3)
                            continue
                        data = await resp.json()

                for upd in data.get("result", []):
                    self._tg_offset = upd["update_id"] + 1

                    # 1. Обработка нажатия инлайн-кнопки «Я УВИДЕЛ — ОСТАНОВИТЬ ДОЗВОН И ПОВТОРЫ»
                    cb = upd.get("callback_query")
                    if cb:
                        cb_id = cb["id"]
                        cb_data = cb.get("data", "")
                        chat_id = str(cb.get("message", {}).get("chat", {}).get("id", ""))
                        if cb_data.startswith("ack:"):
                            short_id = cb_data.split("ack:", 1)[1]
                            stopped = self.alarm.stop_alarm(short_id)
                            msg = "Дозвон и повторные сообщения остановлены." if stopped else "Повторы уже остановлены."
                            await self._answer_callback(cb_id, msg)
                            await self.alarm.send_tg_message(f"✅ <b>{msg}</b>", chat_id=chat_id)
                        continue

                    # 2. Обработка текстовых команд (/start, /stop, /test, /status)
                    msg = upd.get("message")
                    if not msg:
                        continue
                    chat_id = str(msg.get("chat", {}).get("id", ""))
                    text = (msg.get("text") or "").strip()

                    if not self.cfg.tg_chat_id and chat_id:
                        self.cfg.tg_chat_id = chat_id
                        logger.info("Автоматически определен TG_CHAT_ID: %s", chat_id)

                    if text.startswith("/start"):
                        await self.alarm.send_tg_message(
                            "🦎 <b>Охотник за террариумами и ящерицами (Москва) активен!</b>\n\n"
                            "Режим: <b>1 сообщение с повтором каждые 15 сек + голосовой дозвон в Telegram</b>.\n\n"
                            "Команды:\n"
                            "• /status — статистика базы и активных уведомлений\n"
                            "• /test — прислать реальное живое объявление из Москвы с дозвоном\n"
                            "• /stop — остановить все активные дозвоны и повторы",
                            chat_id=chat_id,
                        )
                    elif text.startswith("/stop"):
                        stopped_count = self.alarm.stop_all_alarms()
                        await self.alarm.send_tg_message(
                            f"🛑 <b>Все активные повторы и дозвоны остановлены ({stopped_count} шт.).</b>",
                            chat_id=chat_id,
                        )
                    elif text.startswith("/status"):
                        seen_total = self.storage.count_seen()
                        active_cnt = len(self.alarm.active_alarms)
                        await self.alarm.send_tg_message(
                            f"📊 <b>Статус мониторинга (Москва):</b>\n"
                            f"• Реальных объявлений в базе: <b>{seen_total}</b>\n"
                            f"• Активных дозвонов сейчас: <b>{active_cnt}</b>\n"
                            f"• Интервал опроса: <b>{self.cfg.poll_interval_sec} сек.</b>\n"
                            f"• Лимит цены (даром / символическая): <b>до {self.cfg.max_price_rub} ₽</b>",
                            chat_id=chat_id,
                        )
                    elif text.startswith("/test"):
                        await self.alarm.send_tg_message(
                            "🔎 <i>Ищу самое свежее реальное объявление в Москве...</i>",
                            chat_id=chat_id,
                        )
                        live_items = self.last_found_listings or await self.scraper.poll_all(max_price_override=500)
                        if live_items:
                            real_item = live_items[0]
                            self.alarm.stop_alarm(real_item.item_id[:48])
                            self.alarm.start_alarm(real_item)
                        else:
                            await self.alarm.send_tg_message(
                                "Сейчас в выдаче до 500 ₽ нет активных карточек — жду появления нового объявления.",
                                chat_id=chat_id,
                            )
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Ошибка long-polling Telegram: %s", e)
                await asyncio.sleep(3)

    async def run_single_scan(self, is_initial_seed: bool = False) -> list[Listing]:
        logger.info("Сканирую площадки Москвы (Юла, Авито, ВК, Telegram)...")
        found = await self.scraper.poll_all()
        if found:
            self.last_found_listings = found

        new_items: list[Listing] = []
        for item in found:
            if not self.storage.is_seen(item.item_id):
                self.storage.mark_seen(item, acknowledged=is_initial_seed)
                new_items.append(item)

        if not new_items:
            logger.info("Новых объявлений нет (всего подходящих в выдаче: %d).", len(found))
            return []

        if is_initial_seed and not self.alert_on_first_scan:
            logger.info(
                "Первый запуск: найдено %d реальных объявлений. Отправляю сводку в Telegram.",
                len(new_items),
            )
            lines = [
                f"🦎 <b>Реальные объявления в Москве (до {self.cfg.max_price_rub} ₽), которые висят прямо сейчас:</b>\n"
            ]
            for idx, it in enumerate(new_items[:5], 1):
                lines.append(
                    f"{idx}. <b>{html.escape(it.title)}</b> — <code>{html.escape(it.price)}</code>\n"
                    f"📍 {html.escape(it.location)} | <a href=\"{html.escape(it.url)}\">👉 Прямая ссылка на объявление</a>\n"
                )
            lines.append("\n🔔 <i>Начиная с этой секунды любое НОВОЕ объявление запустит спам одним сообщением + дозвон!</i>")
            await self.alarm.send_tg_message("\n".join(lines))
        else:
            for item in new_items:
                self.alarm.start_alarm(item)

        return new_items

    async def monitor_loop(self) -> None:
        is_empty_db = self.storage.count_seen() == 0
        await self.run_single_scan(is_initial_seed=is_empty_db)

        while self._running:
            await asyncio.sleep(self.cfg.poll_interval_sec)
            if not self._running:
                break
            await self.run_single_scan(is_initial_seed=False)

    async def run(self) -> None:
        tg_task = asyncio.create_task(self.telegram_listener_loop())
        mon_task = asyncio.create_task(self.monitor_loop())
        try:
            await asyncio.gather(tg_task, mon_task)
        except asyncio.CancelledError:
            pass
        finally:
            self.alarm.stop_all_alarms()
            self.storage.close()


async def main_async() -> None:
    parser = argparse.ArgumentParser(
        description="Охотник за бесплатными террариумами и ящерицами в Москве"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Просканировать площадки один раз, вывести найденные объявления и выйти",
    )
    parser.add_argument(
        "--alert-existing",
        action="store_true",
        help="Включить дозвон и спам даже на те объявления, которые уже висели до первого запуска бота",
    )
    args = parser.parse_args()

    cfg = Config()
    bot = ReptileHunterBot(cfg, alert_on_first_scan=args.alert_existing)

    if args.once:
        items = await bot.run_single_scan(is_initial_seed=True)
        logger.info("Однократное сканирование завершено. Найдено реальных: %d", len(items))
        bot.storage.close()
        return

    await bot.run()


if __name__ == "__main__":
    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        print("\n[!] Остановлено пользователем.")
