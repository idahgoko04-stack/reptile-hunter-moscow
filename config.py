import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


@dataclass
class Config:
    tg_bot_token: str = os.getenv("TG_BOT_TOKEN", "").strip()
    tg_chat_id: str = os.getenv("TG_CHAT_ID", "").strip()
    callmebot_tg_user: str = os.getenv("CALLMEBOT_TG_USER", "@whywhenwhy").strip()
    vk_access_token: str = os.getenv("VK_ACCESS_TOKEN", "").strip()

    poll_interval_sec: int = int(os.getenv("POLL_INTERVAL_SEC", "45"))
    max_price_rub: int = int(os.getenv("MAX_PRICE_RUB", "300"))
    spam_burst_count: int = int(os.getenv("SPAM_BURST_COUNT", "1"))
    spam_repeat_interval_sec: int = int(os.getenv("SPAM_REPEAT_INTERVAL_SEC", "15"))
    spam_max_repeats: int = int(os.getenv("SPAM_MAX_REPEATS", "20"))
    local_pc_siren: bool = False

    db_path: Path = BASE_DIR / "seen_listings.db"

    # Поисковые запросы для Авито (Москва, сортировка по дате s=104)
    avito_queries: list[dict] = field(default_factory=lambda: [
        {
            "name": "Авито: Террариум даром",
            "url": "https://www.avito.ru/moskva/tovary_dlya_zhivotnyh?cd=1&pmax=100&q=%D1%82%D0%B5%D1%80%D1%80%D0%B0%D1%80%D0%B8%D1%83%D0%BC&s=104",
        },
        {
            "name": "Авито: Террариум бесплатно/отдам",
            "url": "https://www.avito.ru/moskva?cd=1&pmax=150&q=%D1%82%D0%B5%D1%80%D1%80%D0%B0%D1%80%D0%B8%D1%83%D0%BC+%D0%B4%D0%B0%D1%80%D0%BE%D0%BC&s=104",
        },
        {
            "name": "Авито: Текущий аквариум под террариум",
            "url": "https://www.avito.ru/moskva/tovary_dlya_zhivotnyh/akvarium?cd=1&pmax=100&q=%D0%B0%D0%BA%D0%B2%D0%B0%D1%80%D0%B8%D1%83%D0%BC+%D1%82%D0%B5%D1%87%D0%B5%D1%82&s=104",
        },
        {
            "name": "Авито: Эублефар в дар",
            "url": "https://www.avito.ru/moskva/drugie_zhivotnye?cd=1&pmax=300&q=%D1%8D%D1%83%D0%B1%D0%BB%D0%B5%D1%84%D0%B0%D1%80&s=104",
        },
        {
            "name": "Авито: Бородатая агама в дар",
            "url": "https://www.avito.ru/moskva/drugie_zhivotnye?cd=1&pmax=300&q=%D0%B0%D0%B3%D0%B0%D0%BC%D0%B0&s=104",
        },
        {
            "name": "Авито: Ящерица / Геккон / Бананоед в дар",
            "url": "https://www.avito.ru/moskva/drugie_zhivotnye?cd=1&pmax=300&q=%D1%8F%D1%89%D0%B5%D1%80%D0%B8%D1%86%D0%B0+%D0%B3%D0%B5%D0%BA%D0%BA%D0%BE%D0%BD&s=104",
        },
    ])

    # Поисковые запросы для Юлы (Москва)
    youla_queries: list[dict] = field(default_factory=lambda: [
        {
            "name": "Юла: Террариум даром",
            "url": "https://youla.ru/moskva/zhivotnye/tovary?q=%D1%82%D0%B5%D1%80%D1%80%D0%B0%D1%80%D0%B8%D1%83%D0%BC%20%D0%B4%D0%B0%D1%80%D0%BE%D0%BC",
        },
        {
            "name": "Юла: Эублефар / Ящерица",
            "url": "https://youla.ru/moskva/zhivotnye?q=%D1%8D%D1%83%D0%B1%D0%BB%D0%B5%D1%84%D0%B0%D1%80%20%D0%B4%D0%B0%D1%80%D0%BE%D0%BC",
        },
    ])

    # Открытые Telegram-каналы («Отдам даром Москва» и барахолки), которые парсятся через веб-превью t.me/s/ без аккаунта
    tg_public_channels: list[str] = field(default_factory=lambda: [
        "otdam_darom_msk",
        "darom_moskva",
        "otdam_darom_moskva_mo",
        "baraholka_moskva_darom",
        "otdam_darom_v_moskve",
    ])

    # Открытые паблики ВК по рептилиям и «Отдам даром» (парсятся и через API, и через веб)
    vk_public_groups: list[str] = field(default_factory=lambda: [
        "reptilife_help",
        "exotic_trade",
        "prodazha_reptiliy",
        "otdam_darom_msk",
    ])

    # Поисковые фразы для глобального поиска ВК (newsfeed.search)
    vk_search_queries: list[str] = field(default_factory=lambda: [
        "отдам террариум москва",
        "террариум даром москва",
        "эублефар в добрые руки москва",
        "агама в добрые руки москва",
        "отдам ящерицу москва",
        "отдам геккона москва",
    ])
