import asyncio
import json
import logging
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import aiohttp

from config import Config
from filters import is_matching_listing
from storage import Listing

logger = logging.getLogger("reptile_hunter.scrapers")

try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession
    HAS_CURL_CFFI = True
except ImportError:
    HAS_CURL_CFFI = False

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
}

YOULA_GQL_URL = "https://api-gw.youla.io/federation/graphql"
YOULA_GQL_HASH = "6e7275a709ca5eb1df17abfb9d5d68212ad910dd711d55446ed6fa59557e2602"
YOULA_MOSCOW_CITY_ID = "576d0612d53f3d80945f8b5d"


class MultiSourceScraper:
    def __init__(self, config: Config):
        self.cfg = config

    async def _fetch_text(self, url: str, timeout: int = 20) -> str:
        """Загружает страницу через curl_cffi (с TLS-отпечатком Chrome) или aiohttp."""
        if HAS_CURL_CFFI:
            try:
                async with CurlAsyncSession(impersonate="chrome120", verify=False, timeout=timeout) as s:
                    resp = await s.get(url, headers=DEFAULT_HEADERS)
                    if resp.status_code == 200:
                        return resp.text
                    logger.debug("curl_cffi status %s for %s", resp.status_code, url)
            except Exception as e:
                logger.debug("curl_cffi error on %s: %s", url, e)

        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(headers=DEFAULT_HEADERS, connector=connector) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                if resp.status == 200:
                    return await resp.text()
                return ""

    # =========================================================================
    # 1. ЮЛА GRAPHQL API (Москва — реальные прямые ссылки на карточки товаров)
    # =========================================================================
    async def scrape_youla(self, max_price_override: int | None = None) -> list[Listing]:
        results: list[Listing] = []
        price_limit = max_price_override if max_price_override is not None else self.cfg.max_price_rub
        search_terms = [
            "террариум",
            "эублефар",
            "ящерица",
            "геккон",
            "агама",
            "аквариум даром",
            "аквариум течет",
        ]

        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(headers=DEFAULT_HEADERS, connector=connector) as session:
            for term in search_terms:
                for sort_mode in ("PRICE_ASC", "DATE_PUBLISHED_DESC"):
                    payload = {
                        "operationName": "catalogProductsBoard",
                        "variables": {
                            "sort": sort_mode,
                            "attributes": [
                                {"slug": "price", "value": None, "from": 0, "to": max(price_limit * 100, 30000)}
                            ],
                            "datePublished": None,
                            "location": {
                                "latitude": 55.7558,
                                "longitude": 37.6173,
                                "city": YOULA_MOSCOW_CITY_ID,
                                "distanceMax": None,
                            },
                            "search": term,
                            "cursor": "",
                        },
                        "extensions": {
                            "persistedQuery": {
                                "version": 1,
                                "sha256Hash": YOULA_GQL_HASH,
                            }
                        },
                    }
                    try:
                        async with session.post(
                            YOULA_GQL_URL, json=payload, timeout=aiohttp.ClientTimeout(total=15)
                        ) as resp:
                            if resp.status != 200:
                                continue
                            data = await resp.json()
                            items = ((data.get("data") or {}).get("feed") or {}).get("items") or []
                            for it in items:
                                p = (it or {}).get("product")
                                if not p:
                                    continue
                                prod_id = p.get("id") or ""
                                title = (p.get("name") or "").strip()
                                rel_url = p.get("url") or ""
                                if not (prod_id and title and rel_url):
                                    continue
                                # Проверяем, что это Москва или МО
                                full_url = urljoin("https://youla.ru", rel_url)

                                raw_price_kop = (((p.get("price") or {}).get("realPrice") or {}).get("price")) or 0
                                price_rub = raw_price_kop // 100
                                price_text = (p.get("price") or {}).get("realPriceText") or "Бесплатно"
                                if p.get("isFree") or price_rub == 0:
                                    price_text = "Бесплатно"
                                    price_rub = 0

                                if price_rub > price_limit:
                                    continue

                                loc = ((p.get("location") or {}).get("description")) or "Москва"
                                images = p.get("images") or []
                                img_url = images[0].get("url", "") if images else ""

                                matched, category = is_matching_listing(
                                    title=title,
                                    description="",
                                    price_str=str(price_rub),
                                    max_price_rub=price_limit,
                                    require_free_marker_in_text=False,
                                )
                                if matched:
                                    results.append(
                                        Listing(
                                            item_id=f"youla_{prod_id}",
                                            source=f"Юла ({term})",
                                            title=title,
                                            url=full_url,
                                            price=price_text,
                                            location=loc,
                                            image_url=img_url,
                                            category=category,
                                        )
                                    )
                    except Exception as e:
                        logger.debug("Ошибка Youla GraphQL (%s): %s", term, e)
                    await asyncio.sleep(1.1)
        return results

    # =========================================================================
    # 2. АВИТО (Москва — только реальные карточки с прямыми ссылками)
    # =========================================================================
    async def scrape_avito(self, max_price_override: int | None = None) -> list[Listing]:
        results: list[Listing] = []
        price_limit = max_price_override if max_price_override is not None else self.cfg.max_price_rub
        for q in self.cfg.avito_queries:
            name = q["name"]
            url = q["url"]
            try:
                html = await self._fetch_text(url)
                if not html:
                    continue
                soup = BeautifulSoup(html, "lxml")
                items = soup.select('div[data-marker="item"]')
                for item in items[:15]:
                    item_id = item.get("data-item-id") or item.get("id") or ""
                    title_el = (
                        item.select_one('[itemprop="name"]')
                        or item.select_one('a[data-marker="item-title"]')
                        or item.select_one("h3")
                    )
                    link_el = item.select_one('a[data-marker="item-title"]') or item.select_one("a[href]")
                    price_el = (
                        item.select_one('[data-marker="item-price"]')
                        or item.select_one('[itemprop="price"]')
                    )
                    geo_el = item.select_one('[data-marker="item-address"]')
                    desc_el = item.select_one('meta[itemprop="description"]')
                    img_el = item.select_one("img")

                    if not title_el or not link_el:
                        continue

                    title = title_el.get_text(" ", strip=True)
                    href = link_el.get("href", "")
                    if not href or "?q=" in href:
                        continue
                    full_url = urljoin("https://www.avito.ru", href)
                    if not item_id:
                        item_id = href.split("?")[0]

                    price_str = "Бесплатно"
                    if price_el:
                        if price_el.has_attr("content"):
                            price_str = f"{price_el['content']} ₽"
                        else:
                            price_str = price_el.get_text(" ", strip=True)

                    location = geo_el.get_text(" ", strip=True) if geo_el else "Москва"
                    description = desc_el.get("content", "") if desc_el else ""
                    image_url = img_el.get("src", "") if img_el else ""

                    matched, category = is_matching_listing(
                        title=title,
                        description=description,
                        price_str=price_str,
                        max_price_rub=price_limit,
                        require_free_marker_in_text=False,
                    )
                    if matched:
                        results.append(
                            Listing(
                                item_id=f"avito_{item_id}",
                                source=name,
                                title=title,
                                url=full_url,
                                price=price_str,
                                location=location,
                                description=description[:300],
                                image_url=image_url,
                                category=category,
                            )
                        )
            except Exception as e:
                logger.warning("Ошибка при проверке %s: %s", name, e)
            await asyncio.sleep(1.5)
        return results

    # =========================================================================
    # 3. TELEGRAM КАНАЛЫ («Отдам даром Москва» через t.me/s/ без авторизации)
    # =========================================================================
    async def scrape_telegram_channels(self) -> list[Listing]:
        results: list[Listing] = []
        for channel in self.cfg.tg_public_channels:
            url = f"https://t.me/s/{channel}"
            try:
                html = await self._fetch_text(url)
                if not html:
                    continue
                soup = BeautifulSoup(html, "lxml")
                messages = soup.select("div.tgme_widget_message")
                for msg in messages[-25:]:
                    post_id = msg.get("data-post") or ""
                    text_el = msg.select_one("div.tgme_widget_message_text")
                    if not text_el or not post_id:
                        continue
                    text = text_el.get_text(" ", strip=True)
                    post_url = f"https://t.me/{post_id}"

                    matched, category = is_matching_listing(
                        title=text[:120],
                        description=text,
                        price_str="Бесплатно",
                        max_price_rub=self.cfg.max_price_rub,
                        require_free_marker_in_text=True,
                    )
                    if matched:
                        results.append(
                            Listing(
                                item_id=f"tg_{post_id.replace('/', '_')}",
                                source=f"Telegram @{channel}",
                                title=text[:110] + ("..." if len(text) > 110 else ""),
                                url=post_url,
                                price="Даром",
                                location="Москва",
                                description=text[:350],
                                category=category,
                            )
                        )
            except Exception as e:
                logger.warning("Ошибка при парсинге TG @%s: %s", channel, e)
            await asyncio.sleep(0.8)
        return results

    # =========================================================================
    # 4. ВКОНТАКТЕ (Глобальный поиск newsfeed.search при наличии VK_ACCESS_TOKEN)
    # =========================================================================
    async def scrape_vk(self) -> list[Listing]:
        results: list[Listing] = []
        if not self.cfg.vk_access_token:
            return results

        for query in self.cfg.vk_search_queries:
            api_url = (
                "https://api.vk.com/method/newsfeed.search"
                f"?q={query}&count=15&v=5.199&access_token={self.cfg.vk_access_token}"
            )
            try:
                raw = await self._fetch_text(api_url)
                if not raw:
                    continue
                data = json.loads(raw)
                items = data.get("response", {}).get("items", [])
                for post in items:
                    owner_id = post.get("owner_id")
                    post_id = post.get("id")
                    text = post.get("text", "")
                    if not text or not owner_id or not post_id:
                        continue
                    if "москв" not in text.lower() and "мск" not in text.lower():
                        continue

                    matched, category = is_matching_listing(
                        title=text[:120],
                        description=text,
                        price_str="В дар",
                        max_price_rub=self.cfg.max_price_rub,
                        require_free_marker_in_text=True,
                    )
                    if matched:
                        post_url = f"https://vk.com/wall{owner_id}_{post_id}"
                        results.append(
                            Listing(
                                item_id=f"vk_{owner_id}_{post_id}",
                                source=f"ВК Поиск ({query})",
                                title=text[:110].replace("\n", " ") + "...",
                                url=post_url,
                                price="В добрые руки / Даром",
                                location="Москва",
                                description=text[:350],
                                category=category,
                            )
                        )
            except Exception as e:
                logger.warning("Ошибка VK API (%s): %s", query, e)
            await asyncio.sleep(0.6)

        return results

    async def poll_all(self, max_price_override: int | None = None) -> list[Listing]:
        """Запускает опрос всех площадок параллельно."""
        tasks = [
            self.scrape_youla(max_price_override=max_price_override),
            self.scrape_avito(max_price_override=max_price_override),
            self.scrape_telegram_channels(),
            self.scrape_vk(),
        ]
        batches = await asyncio.gather(*tasks, return_exceptions=True)
        found: list[Listing] = []
        seen_ids: set[str] = set()
        for b in batches:
            if isinstance(b, list):
                for item in b:
                    if item.item_id not in seen_ids:
                        seen_ids.add(item.item_id)
                        found.append(item)
            elif isinstance(b, Exception):
                logger.error("Ошибка в одном из модулей мониторинга: %s", b)
        return found
