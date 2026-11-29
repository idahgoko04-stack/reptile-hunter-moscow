import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Listing:
    item_id: str
    source: str
    title: str
    url: str
    price: str
    location: str = "Москва"
    description: str = ""
    image_url: str = ""
    category: str = "🦎 Рептилия / Террариум"


def normalize_title(title: str) -> str:
    return " ".join((title or "").lower().split())[:120]


class Storage:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        with self.conn:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_listings (
                    item_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    price TEXT,
                    location TEXT,
                    created_at INTEGER NOT NULL,
                    acknowledged INTEGER DEFAULT 0
                )
                """
            )
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS blacklisted_items (
                    item_id TEXT PRIMARY KEY,
                    norm_title TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )
                """
            )

    def is_blacklisted(self, item_id: str, title: str = "") -> bool:
        short_id = item_id[:48]
        cur = self.conn.execute(
            "SELECT 1 FROM blacklisted_items WHERE item_id = ? OR item_id LIKE ? LIMIT 1",
            (item_id, f"{short_id}%"),
        )
        if cur.fetchone() is not None:
            return True
        norm = normalize_title(title)
        if norm:
            cur2 = self.conn.execute(
                "SELECT 1 FROM blacklisted_items WHERE norm_title = ? LIMIT 1",
                (norm,),
            )
            if cur2.fetchone() is not None:
                return True
        return False

    def blacklist_item(self, short_or_full_id: str, title: str = "") -> None:
        norm = normalize_title(title)
        if not norm:
            cur = self.conn.execute(
                "SELECT title FROM seen_listings WHERE item_id LIKE ? LIMIT 1",
                (f"{short_or_full_id}%",),
            )
            row = cur.fetchone()
            if row and row[0]:
                norm = normalize_title(row[0])
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO blacklisted_items (item_id, norm_title, created_at)
                VALUES (?, ?, ?)
                """,
                (short_or_full_id, norm or short_or_full_id, int(time.time())),
            )
            self.conn.execute(
                "UPDATE seen_listings SET acknowledged = 1 WHERE item_id LIKE ?",
                (f"{short_or_full_id}%",),
            )

    def count_blacklisted(self) -> int:
        cur = self.conn.execute("SELECT COUNT(*) FROM blacklisted_items")
        row = cur.fetchone()
        return row[0] if row else 0

    def is_seen(self, item_id: str) -> bool:
        cur = self.conn.execute(
            "SELECT 1 FROM seen_listings WHERE item_id = ? LIMIT 1", (item_id,)
        )
        return cur.fetchone() is not None

    def mark_seen(self, listing: Listing, acknowledged: bool = False) -> bool:
        """Возвращает True, если запись новая и только что добавлена."""
        if self.is_seen(listing.item_id):
            return False
        with self.conn:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO seen_listings
                (item_id, source, title, url, price, location, created_at, acknowledged)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    listing.item_id,
                    listing.source,
                    listing.title,
                    listing.url,
                    listing.price,
                    listing.location,
                    int(time.time()),
                    1 if acknowledged else 0,
                ),
            )
        return True

    def acknowledge(self, item_id: str) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE seen_listings SET acknowledged = 1 WHERE item_id LIKE ?",
                (f"{item_id}%",),
            )

    def acknowledge_all(self) -> None:
        with self.conn:
            self.conn.execute("UPDATE seen_listings SET acknowledged = 1")

    def count_seen(self) -> int:
        cur = self.conn.execute("SELECT COUNT(*) FROM seen_listings")
        row = cur.fetchone()
        return row[0] if row else 0

    def close(self) -> None:
        self.conn.close()
