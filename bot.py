import argparse
import asyncio
import html
import logging
import aiohttp

from config import Config
from notifier import AlarmEngine, MAIN_REPLY_KEYBOARD, SCAN_INLINE_KEYBOARD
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
        self._scan_lock = asyncio.Lock()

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

    async def handle_manual_force_scan(self, chat_id: str, show_all_even_if_seen: bool = False) -> None:
        """
        Принудительный поиск по всем площадкам по нажатию кнопки пользователем.
        Всегда исключает товары, добавленные в ЧС («🚫 НЕ ДАРОМ / УСЛУГА»).
        """
        if self._scan_lock.locked():
            await self.alarm.send_tg_message(
                "⏳ <i>Поиск уже идёт прямо сейчас, подожди пару секунд...</i>",
                chat_id=chat_id,
            )
            return

        async with self._scan_lock:
            await self.alarm.send_tg_message(
                "🔎 <b>Запущен принудительный обход всех площадок Москвы (Юла, Авито, Telegram, ВК)...</b>",
                reply_markup=MAIN_REPLY_KEYBOARD,
                chat_id=chat_id,
            )
            raw_found = await self.scraper.poll_all(max_price_override=max(self.cfg.max_price_rub, 400))
            # Исключаем товары из Чёрного списка ("НЕ ДАРОМ / УСЛУГА")
            found = [
                it for it in raw_found
                if not self.storage.is_blacklisted(it.item_id, it.title)
            ]
            if found:
                self.last_found_listings = found

            new_items: list[Listing] = []
            for item in found:
                if not self.storage.is_seen(item.item_id):
                    self.storage.mark_seen(item, acknowledged=False)
                    new_items.append(item)

            if new_items and not show_all_even_if_seen:
                await self.alarm.send_tg_message(
                    f"🔥 <b>Найдено новых объявлений: {len(new_items)} шт.! Запускаю оповещение:</b>",
                    reply_markup=SCAN_INLINE_KEYBOARD,
                    chat_id=chat_id,
                )
                for item in new_items:
                    self.alarm.start_alarm(item)
                return

            if not found:
                await self.alarm.send_tg_message(
                    "📭 <b>Все площадки проверены.</b>\n"
                    f"Активных бесплатных лотов (до {max(self.cfg.max_price_rub, 400)} ₽, кроме скрытых тобой в ЧС) сейчас нет.\n"
                    "Можешь нажать кнопку ниже в любой момент для повторной проверки.",
                    reply_markup=SCAN_INLINE_KEYBOARD,
                    chat_id=chat_id,
                )
                return

            intro = (
                f"📋 <b>Актуальные лоты в Москве ({len(found)} шт., без скрытых в ЧС):</b>\n"
                "Нажми <b>«🚫 НЕ ДАРОМ / УСЛУГА»</b> под любой карточкой, чтобы навсегда скрыть её:"
                if show_all_even_if_seen
                else f"✅ <b>Площадки проверены!</b> Новых лотов за последние секунды не появилось.\n"
                     f"Вот <b>актуальные объявления ({len(found)} шт.)</b> — ненужные можно сразу отправить в ЧС кнопкой <b>«🚫 НЕ ДАРОМ / УСЛУГА»</b>:"
            )
            await self.alarm.send_tg_message(intro, chat_id=chat_id)
            for it in found[:5]:
                await self.alarm.send_tg_message(
                    self.alarm.build_card_html(it, is_digest=True),
                    reply_markup=self.alarm.build_inline_keyboard(it, is_read=True),
                    chat_id=chat_id,
                )
                await asyncio.sleep(0.3)

    async def telegram_listener_loop(self) -> None:
        """Слушает нажатия кнопок «✅ ПРОЧИТАЛ», «🚫 НЕ ДАРОМ / УСЛУГА», принудительного поиска и команд."""
        if not self.cfg.tg_bot_token:
            logger.warning("TG_BOT_TOKEN не задан в .env — отправка сообщений в Telegram ожидает настройки токена.")
            return

        logger.info("Запущен слушатель команд и кнопок Telegram...")
        base_url = f"https://api.telegram.org/bot{self.cfg.tg_bot_token}/getUpdates"

        if self.cfg.tg_chat_id:
            await self.alarm.send_tg_message(
                "🟢 <b>Бот обновлён!</b>\n"
                "Под каждой карточкой теперь есть кнопка <b>«🚫 НЕ ДАРОМ / УСЛУГА»</b> — она навсегда блокирует мусорное объявление (по ID и названию), чтобы оно больше никогда не прилетало:",
                reply_markup=MAIN_REPLY_KEYBOARD,
            )
            await self.alarm.send_tg_message(
                "👇 <b>Панель быстрого управления:</b>",
                reply_markup=SCAN_INLINE_KEYBOARD,
            )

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

                    # 1. Обработка нажатия инлайн-кнопок под сообщениями
                    cb = upd.get("callback_query")
                    if cb:
                        cb_id = cb["id"]
                        cb_data = cb.get("data", "")
                        msg_obj = cb.get("message") or {}
                        chat_id = str((msg_obj.get("chat") or {}).get("id", ""))
                        message_id = msg_obj.get("message_id")

                        if cb_data.startswith("ack:"):
                            short_id = cb_data.split("ack:", 1)[1]
                            self.alarm.stop_alarm(short_id)
                            await self._answer_callback(cb_id, "☑️ Отмечено прочитанным! Повторы и дозвон остановлены.")
                            if chat_id and message_id:
                                await self.alarm.edit_message_reply_markup(
                                    chat_id=chat_id,
                                    message_id=message_id,
                                    reply_markup=self.alarm.build_read_keyboard_for_short_id(short_id),
                                )
                        elif cb_data.startswith("ban:"):
                            short_id = cb_data.split("ban:", 1)[1]
                            self.alarm.ban_listing(short_id)
                            self.last_found_listings = [
                                it for it in self.last_found_listings
                                if not it.item_id.startswith(short_id)
                            ]
                            await self._answer_callback(
                                cb_id,
                                "🚫 Добавлено в ЧС (Не даром / Услуга)! Это объявление больше никогда не прилетит.",
                            )
                            if chat_id and message_id:
                                await self.alarm.edit_message_reply_markup(
                                    chat_id=chat_id,
                                    message_id=message_id,
                                    reply_markup=self.alarm.build_banned_keyboard_for_short_id(short_id),
                                )
                        elif cb_data == "read_all":
                            stopped_cnt = self.alarm.stop_all_alarms()
                            await self._answer_callback(
                                cb_id,
                                f"☑️ Всё отмечено прочитанным! Остановлено активных уведомлений: {stopped_cnt}",
                            )
                            if chat_id and message_id:
                                read_kb = {
                                    "inline_keyboard": [
                                        [
                                            {"text": "☑️ ПРОЧИТАНО", "callback_data": "read_all"},
                                            {"text": "🔄 ИСКАТЬ ЗАНОВО", "callback_data": "force_scan"},
                                        ],
                                        [
                                            {"text": "📋 ПОКАЗАТЬ ВСЕ АКТУАЛЬНЫЕ ЛОТЫ", "callback_data": "force_all"}
                                        ],
                                    ]
                                }
                                await self.alarm.edit_message_reply_markup(
                                    chat_id=chat_id,
                                    message_id=message_id,
                                    reply_markup=read_kb,
                                )
                        elif cb_data == "force_scan":
                            await self._answer_callback(cb_id, "Запускаю принудительный поиск...")
                            asyncio.create_task(self.handle_manual_force_scan(chat_id, show_all_even_if_seen=False))
                        elif cb_data == "force_all":
                            await self._answer_callback(cb_id, "Загружаю все актуальные лоты...")
                            asyncio.create_task(self.handle_manual_force_scan(chat_id, show_all_even_if_seen=True))
                        continue

                    # 2. Обработка текстовых команд и кнопок нижней клавиатуры
                    msg = upd.get("message")
                    if not msg:
                        continue
                    chat_id = str(msg.get("chat", {}).get("id", ""))
                    text = (msg.get("text") or "").strip()
                    low_text = text.lower()

                    if not self.cfg.tg_chat_id and chat_id:
                        self.cfg.tg_chat_id = chat_id
                        logger.info("Автоматически определен TG_CHAT_ID: %s", chat_id)

                    if text.startswith("/start"):
                        await self.alarm.send_tg_message(
                            "🦎 <b>Охотник за террариумами и ящерицами (Москва) активен!</b>\n\n"
                            "• <b>«✅ ПРОЧИТАЛ»</b> — останавливает повторы и дозвон.\n"
                            "• <b>«🚫 НЕ ДАРОМ / УСЛУГА»</b> — навсегда кидает объявление в ЧС, чтобы оно больше никогда не прилетало:",
                            reply_markup=MAIN_REPLY_KEYBOARD,
                            chat_id=chat_id,
                        )
                        await self.alarm.send_tg_message(
                            "👇 <b>Быстрые кнопки управления:</b>",
                            reply_markup=SCAN_INLINE_KEYBOARD,
                            chat_id=chat_id,
                        )
                    elif (
                        "прочитал" in low_text
                        or text.startswith("/read")
                        or text.startswith("/stop")
                        or "остановить" in low_text
                    ):
                        stopped_count = self.alarm.stop_all_alarms()
                        await self.alarm.send_tg_message(
                            f"☑️ <b>Отмечено как прочитанное!</b> Все активные повторы и дозвоны остановлены ({stopped_count} шт.).",
                            reply_markup=SCAN_INLINE_KEYBOARD,
                            chat_id=chat_id,
                        )
                    elif (
                        text.startswith("/scan")
                        or text.startswith("/search")
                        or "принудительный поиск" in low_text
                        or "искать" in low_text
                    ):
                        asyncio.create_task(self.handle_manual_force_scan(chat_id, show_all_even_if_seen=False))
                    elif "все актуальные" in low_text or text.startswith("/all"):
                        asyncio.create_task(self.handle_manual_force_scan(chat_id, show_all_even_if_seen=True))
                    elif text.startswith("/status") or "статус" in low_text:
                        seen_total = self.storage.count_seen()
                        banned_total = self.storage.count_blacklisted()
                        active_cnt = len(self.alarm.active_alarms)
                        await self.alarm.send_tg_message(
                            f"📊 <b>Статус мониторинга (Москва):</b>\n"
                            f"• Реальных объявлений в базе: <b>{seen_total}</b>\n"
                            f"• Заблокировано в ЧС («Не даром / Услуга»): <b>{banned_total}</b>\n"
                            f"• Активных непрочитанных дозвонов: <b>{active_cnt}</b>\n"
                            f"• Авто-интервал опроса: <b>каждые {self.cfg.poll_interval_sec} сек.</b>\n"
                            f"• Лимит цены (даром / символическая): <b>до {self.cfg.max_price_rub} ₽</b>",
                            reply_markup=SCAN_INLINE_KEYBOARD,
                            chat_id=chat_id,
                        )
                    elif text.startswith("/test"):
                        await self.alarm.send_tg_message(
                            "🔎 <i>Ищу самое свежее реальное объявление в Москве...</i>",
                            chat_id=chat_id,
                        )
                        raw_live = self.last_found_listings or await self.scraper.poll_all(max_price_override=500)
                        live_items = [
                            it for it in raw_live
                            if not self.storage.is_blacklisted(it.item_id, it.title)
                        ]
                        if live_items:
                            real_item = live_items[0]
                            self.alarm.stop_alarm(real_item.item_id[:48])
                            self.alarm.start_alarm(real_item)
                        else:
                            await self.alarm.send_tg_message(
                                "Сейчас в выдаче до 500 ₽ (кроме скрытых в ЧС) нет активных карточек — жду появления нового объявления.",
                                reply_markup=SCAN_INLINE_KEYBOARD,
                                chat_id=chat_id,
                            )
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Ошибка long-polling Telegram: %s", e)
                await asyncio.sleep(3)

    async def run_single_scan(self, is_initial_seed: bool = False) -> list[Listing]:
        logger.info("Сканирую площадки Москвы (Юла, Авито, ВК, Telegram)...")
        raw_found = await self.scraper.poll_all()
        found = [
            it for it in raw_found
            if not self.storage.is_blacklisted(it.item_id, it.title)
        ]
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
                "Первый запуск: найдено %d реальных объявлений. Отправляю карточки в Telegram.",
                len(new_items),
            )
            await self.alarm.send_tg_message(
                f"🦎 <b>Реальные объявления в Москве (до {self.cfg.max_price_rub} ₽), которые висят прямо сейчас:</b>\n"
                "Лишние или не бесплатные лоты можешь сразу скрыть кнопкой <b>«🚫 НЕ ДАРОМ / УСЛУГА»</b>:"
            )
            for it in new_items[:5]:
                await self.alarm.send_tg_message(
                    self.alarm.build_card_html(it, is_digest=True),
                    reply_markup=self.alarm.build_inline_keyboard(it, is_read=True),
                )
                await asyncio.sleep(0.3)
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
