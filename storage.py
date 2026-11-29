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
