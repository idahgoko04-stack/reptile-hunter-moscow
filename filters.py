import re

# Целевые слова: террариумы, подходящие емкости и ящерицы
TARGET_KEYWORDS = [
    "террариум",
    "терариум",
    "терр ",
    "экзотерра",
    "exo terra",
    "exoterra",
    "эублефар",
    "агама",
    "бородатая",
    "геккон",
    "бананоед",
    "реснитчатый",
    "ящериц",
    "хамелеон",
    "сцинк",
    "игуан",
    "варан",
    "фельзум",
    "анолис",
    "акантозавр",
    "шипохвост",
    "рептили",
]

# Особый случай: аквариум, который течет или с трещиной (идеально под сухой террариум даром)
AQUARIUM_LEAK_KEYWORDS = [
    "течет",
    "течёт",
    "подтекает",
    "трещин",
    "не держит воду",
    "под террариум",
    "как террариум",
    "для сухопутных",
    "для рептилий",
]

# Признаки бесплатной отдачи или символической цены
FREE_MARKERS = [
    "даром",
    "бесплатно",
    "в дар",
    "в добрые руки",
    "в хорошие руки",
    "отдам",
    "отдаю",
    "за шоколад",
    "за сок",
    "самовывоз бесплатно",
    "0 ₽",
    "0 руб",
    "бесплатный",
]

# Мусорные объявления, услуги, аксессуары и корма, которые нужно жестко отсекать
STOP_WORDS = [
    "передержка",
    "аренда",
    "напрокат",
    "вязка",
    "спаривание",
    "услуг",
    "фотосесси",
    "ремонт террариум",
    "клейка",
    "изготовление на заказ",
    "сделаю на заказ",
    "на заказ",
    "от производителя",
    "сверчки",
    "тараканы",
    "зоофобус",
    "мучной червь",
    "кормовые насекомые",
    "куплю террариум",
    "ищу террариум",
    "приму в дар",
    "возьму в дар",
    "возьму бесплатно",
    "приму бесплатно",
    "ищу эублефара",
    "возьму ящерицу",
    "кормушка",
    "купалка",
    "поилка",
    "внутренний фильтр",
    "компрессор",
    "камни для",
    "грунт для",
    "коряга",
    "декор для",
    "фон для террариума",
    "аксессуары для террариума",
    "улитки",
    "ахатин",
    "креветки",
]


def extract_numeric_price(price_text: str) -> int | None:
    """Извлекает числовую цену из строки вроде '0 ₽', 'Бесплатно', '100 руб.'"""
    if not price_text:
        return None
    low = price_text.lower().strip()
    if any(w in low for w in ("бесплатно", "даром", "в дар", "не указана")):
        return 0
    digits = re.sub(r"[^\d]", "", low)
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def classify_category(text: str) -> str:
    low = text.lower()
    lizard_words = (
        "эублефар",
        "агама",
        "геккон",
        "бананоед",
        "ящериц",
        "хамелеон",
        "сцинк",
        "игуан",
        "варан",
        "фельзум",
        "анолис",
    )
    has_lizard = any(w in low for w in lizard_words)
    has_tank = any(w in low for w in ("террариум", "терариум", "exo terra", "exoterra", "аквариум"))
    if has_lizard and has_tank:
        return "🔥 КОМПЛЕКТ: ЯЩЕРИЦА + ТЕРРАРИУМ"
    if has_lizard:
        return "🦎 ЯЩЕРИЦА В ДАР"
    return "📦 ТЕРРАРИУМ / ЕМКОСТЬ ДАРОМ"


def is_matching_listing(
    title: str,
    description: str = "",
    price_str: str = "",
    max_price_rub: int = 100,
    require_free_marker_in_text: bool = False,
) -> tuple[bool, str]:
    """
    Проверяет, подходит ли объявление.
    Возвращает (подходит_ли, категория).
    """
    full_text = f"{title} {description} {price_str}".lower()

    # 1. Отсекаем стоп-слова (услуги, вязка, аксессуары, корма, "приму в дар")
    for stop in STOP_WORDS:
        if stop in full_text:
            return False, ""

    # 2. Проверяем наличие целевого объекта (террариум/ящерица ИЛИ текущий аквариум)
    has_target = any(kw in full_text for kw in TARGET_KEYWORDS)
    has_leaking_aquarium = "аквариум" in full_text and any(
        lk in full_text for lk in AQUARIUM_LEAK_KEYWORDS
    )

    if not (has_target or has_leaking_aquarium):
        return False, ""

    # 3. Проверяем цену и маркеры бесплатности
    numeric_price = extract_numeric_price(price_str)
    has_free_word = any(fm in full_text for fm in FREE_MARKERS)

    if numeric_price is not None and numeric_price > max_price_rub:
        return False, ""

    if require_free_marker_in_text and not has_free_word:
        return False, ""

    if require_free_marker_in_text:
        paid_match = re.search(r"\b([1-9]\d{3,5})\s*(р|руб|₽)\b", full_text)
        if paid_match:
            return False, ""

    return True, classify_category(full_text)
