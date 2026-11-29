import asyncio
import html
import logging
from urllib.parse import quote_plus
import aiohttp

from config import Config
from storage import Listing, Storage

logger = logging.getLogger("reptile_hunter.notifier")

# Постоянная нижняя клавиатура в Telegram для быстрого принудительного поиска в 1 тап
MAIN_REPLY_KEYBOARD = {
    "keyboard": [
        [{"text": "🔄 Принудительный поиск сейчас"}],
        [{"text": "📋 Показать все актуальные"}, {"text": "📊 Статус"}],
        [{"text": "🛑 Остановить дозвон и повторы"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}

SCAN_INLINE_KEYBOARD = {
    "inline_keyboard": [
        [
            {
                "text": "🔄 ИСКАТЬ ЗАНОВО ПО ВСЕМ ПЛОЩАДКАМ",
                "callback_data": "force_scan",
            }
        ],
        [
            {
                "text": "📋 ПОКАЗАТЬ ВСЕ АКТУАЛЬНЫЕ ЛОТЫ",
                "callback_data": "force_all",
            }
        ],
    ]
}


class AlarmEngine:
    """
    Отправляет 1 сообщение за раз в личный Telegram и делает голосовой дозвон в Telegram (CallMeBot).
    Локальные звуки на ПК (winsound / синтезатор речи) полностью отключены.
    """

    def __init__(self, config: Config, storage: Storage):
        self.cfg = config
        self.storage = storage
        self.active_alarms: dict[str, asyncio.Task] = {}

    async def trigger_telegram_voice_call(self, listing: Listing) -> None:
        """
        Совершает входящий голосовой дозвон в Telegram через бесплатный шлюз CallMeBot.
        """
        if not self.cfg.callmebot_tg_user:
            return

        speech_text = (
            f"Новое объявление в Москве! {listing.title}. "
            f"Цена: {listing.price}. Район: {listing.location}."
        )
        encoded_text = quote_plus(speech_text[:240])
        user = quote_plus(self.cfg.callmebot_tg_user)
        url = (
            f"http://api.callmebot.com/start.php"
            f"?user={user}&text={encoded_text}&lang=ru-RU-Standard-D&rpt=2"
        )
        try:
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False)) as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    body = await resp.text()
                    logger.info("Дозвон в Telegram инициирован (статус %s): %s", resp.status, body[:120])
        except Exception as e:
            logger.warning("Ошибка запуска дозвона CallMeBot: %s", e)

    async def send_tg_message(
        self,
        text: str,
        reply_markup: dict | None = None,
        chat_id: str | None = None,
    ) -> bool:
        target_chat = chat_id or self.cfg.tg_chat_id
        if not (self.cfg.tg_bot_token and target_chat):
            logger.warning("TG_BOT_TOKEN или TG_CHAT_ID не заданы — сообщение не отправлено в Telegram.")
            return False

        api_url = f"https://api.telegram.org/bot{self.cfg.tg_bot_token}/sendMessage"
        payload: dict = {
            "chat_id": target_chat,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup

        try:
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False)) as session:
                async with session.post(api_url, json=payload, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    return resp.status == 200
        except Exception as e:
            logger.warning("Ошибка отправки сообщения в Telegram: %s", e)
            return False

    def _build_card_html(self, listing: Listing, repeat_idx: int = 0) -> str:
        header = (
            "🚨 <b>СРОЧНО! НОВОЕ ОБЪЯВЛЕНИЕ (+ ДОЗВОН)!</b> 🚨"
            if repeat_idx == 0
            else f"🔔 <b>ПОВТОР #{repeat_idx} — ОБЪЯВЛЕНИЕ ЖДЕТ!</b> 🔔"
        )
        desc_block = (
            f"\n📝 <b>Описание:</b> <i>{html.escape(listing.description)}</i>"
            if listing.description
            else ""
        )
        return (
            f"{header}\n\n"
            f"🏷 <b>Категория:</b> {html.escape(listing.category)}\n"
            f"📌 <b>Объявление:</b> <b>{html.escape(listing.title)}</b>\n"
            f"💰 <b>Цена:</b> <code>{html.escape(listing.price)}</code>\n"
            f"📍 <b>Локация:</b> {html.escape(listing.location)}\n"
            f"📡 <b>Источник:</b> {html.escape(listing.source)}"
            f"{desc_block}\n\n"
            f"🔗 <a href=\"{html.escape(listing.url)}\">👉 ОТКРЫТЬ И НАПИСАТЬ ПРОДАВЦУ 👈</a>"
        )

    def _build_inline_keyboard(self, listing: Listing) -> dict:
        short_id = listing.item_id[:48]
        return {
            "inline_keyboard": [
                [
                    {
                        "text": "🚀 ОТКРЫТЬ ОБЪЯВЛЕНИЕ",
                        "url": listing.url,
                    }
                ],
                [
                    {
                        "text": "🛑 Я УВИДЕЛ — ОСТАНОВИТЬ ДОЗВОН И ПОВТОРЫ",
                        "callback_data": f"ack:{short_id}",
                    }
                ],
                [
                    {
                        "text": "🔄 ИСКАТЬ ЗАНОВО ПО ВСЕМ ПЛОЩАДКАМ",
                        "callback_data": "force_scan",
                    }
                ],
            ]
        }

    async def _alarm_loop(self, listing: Listing) -> None:
        short_id = listing.item_id[:48]
        kb = self._build_inline_keyboard(listing)

        logger.info(
            "НАЙДЕНО: [%s] %s (%s) -> %s",
            listing.source,
            listing.title,
            listing.price,
            listing.url,
        )

        # 1. Сразу запускаем голосовой дозвон в Telegram и отправляем ОДНО сообщение
        asyncio.create_task(self.trigger_telegram_voice_call(listing))
        await self.send_tg_message(self._build_card_html(listing, repeat_idx=0), reply_markup=kb)

        # 2. Каждые SPAM_REPEAT_INTERVAL_SEC секунд шлем по ОДНОМУ сообщению и повторяем дозвон, пока не нажмут кнопку
        for repeat in range(1, self.cfg.spam_max_repeats + 1):
            await asyncio.sleep(self.cfg.spam_repeat_interval_sec)
            if short_id not in self.active_alarms:
                return
            await self.send_tg_message(self._build_card_html(listing, repeat_idx=repeat), reply_markup=kb)
            if repeat % 2 == 0:
                asyncio.create_task(self.trigger_telegram_voice_call(listing))

        self.active_alarms.pop(short_id, None)

    def start_alarm(self, listing: Listing) -> None:
        short_id = listing.item_id[:48]
        if short_id in self.active_alarms:
            return
        task = asyncio.create_task(self._alarm_loop(listing))
        self.active_alarms[short_id] = task

    def stop_alarm(self, short_id: str) -> bool:
        task = self.active_alarms.pop(short_id, None)
        if task:
            task.cancel()
            self.storage.acknowledge(short_id)
            return True
        return False

    def stop_all_alarms(self) -> int:
        count = len(self.active_alarms)
        for short_id, task in list(self.active_alarms.items()):
            task.cancel()
            self.storage.acknowledge(short_id)
        self.active_alarms.clear()
        return count
