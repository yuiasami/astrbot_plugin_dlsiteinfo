"""SQLite persistence for DLsite price subscriptions."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Subscription:
    session_id: str
    product_id: str
    product_title: str
    original_price: int
    last_checked_price: int
    subscribe_time: str
    alert_date: str
    daily_alert_count: int


class SubscriptionStore:
    """Keep subscriptions in a plugin-local SQLite database."""

    def __init__(self, database_path: Path) -> None:
        self._connection = sqlite3.connect(database_path)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS subscriptions (
                session_id TEXT NOT NULL,
                product_id TEXT NOT NULL,
                product_title TEXT NOT NULL,
                subscribe_price INTEGER NOT NULL,
                last_checked_price INTEGER NOT NULL,
                subscribe_time TEXT NOT NULL,
                alert_date TEXT NOT NULL DEFAULT '',
                daily_alert_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (session_id, product_id)
            )
            """
        )
        self._migrate_schema()
        self._connection.commit()

    def _migrate_schema(self) -> None:
        """Add rate-limit fields to databases created by earlier releases."""
        columns = {
            row["name"]
            for row in self._connection.execute("PRAGMA table_info(subscriptions)")
        }
        if "alert_date" not in columns:
            self._connection.execute(
                "ALTER TABLE subscriptions ADD COLUMN alert_date TEXT NOT NULL DEFAULT ''"
            )
        if "daily_alert_count" not in columns:
            self._connection.execute(
                """
                ALTER TABLE subscriptions
                ADD COLUMN daily_alert_count INTEGER NOT NULL DEFAULT 0
                """
            )

    def close(self) -> None:
        self._connection.close()

    def add(
        self,
        session_id: str,
        product_id: str,
        product_title: str,
        original_price: int,
        current_price: int,
    ) -> bool:
        cursor = self._connection.execute(
            """
            INSERT OR IGNORE INTO subscriptions (
                session_id, product_id, product_title, subscribe_price,
                last_checked_price, subscribe_time
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                product_id,
                product_title,
                original_price,
                current_price,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        self._connection.commit()
        return cursor.rowcount == 1

    def remove(self, session_id: str, product_id: str) -> Subscription | None:
        subscription = self.get(session_id, product_id)
        if subscription is None:
            return None
        self._connection.execute(
            "DELETE FROM subscriptions WHERE session_id = ? AND product_id = ?",
            (session_id, product_id),
        )
        self._connection.commit()
        return subscription

    def get(self, session_id: str, product_id: str) -> Subscription | None:
        row = self._connection.execute(
            """
            SELECT session_id, product_id, product_title, subscribe_price,
                   last_checked_price, subscribe_time, alert_date, daily_alert_count
            FROM subscriptions
            WHERE session_id = ? AND product_id = ?
            """,
            (session_id, product_id),
        ).fetchone()
        return self._to_subscription(row) if row else None

    def list_for_session(self, session_id: str) -> list[Subscription]:
        rows = self._connection.execute(
            """
            SELECT session_id, product_id, product_title, subscribe_price,
                   last_checked_price, subscribe_time, alert_date, daily_alert_count
            FROM subscriptions
            WHERE session_id = ?
            ORDER BY subscribe_time DESC
            """,
            (session_id,),
        ).fetchall()
        return [self._to_subscription(row) for row in rows]

    def list_all(self) -> list[Subscription]:
        rows = self._connection.execute(
            """
            SELECT session_id, product_id, product_title, subscribe_price,
                   last_checked_price, subscribe_time, alert_date, daily_alert_count
            FROM subscriptions
            ORDER BY subscribe_time ASC
            """
        ).fetchall()
        return [self._to_subscription(row) for row in rows]

    def update_last_checked_price(
        self, session_id: str, product_id: str, price: int
    ) -> None:
        self._connection.execute(
            """
            UPDATE subscriptions
            SET last_checked_price = ?
            WHERE session_id = ? AND product_id = ?
            """,
            (price, session_id, product_id),
        )
        self._connection.commit()

    def update_original_price(
        self, session_id: str, product_id: str, price: int
    ) -> None:
        self._connection.execute(
            """
            UPDATE subscriptions
            SET subscribe_price = ?
            WHERE session_id = ? AND product_id = ?
            """,
            (price, session_id, product_id),
        )
        self._connection.commit()

    def can_send_alert(self, subscription: Subscription, daily_limit: int) -> bool:
        """Return whether this subscription has remaining alerts today."""
        if daily_limit <= 0:
            return False
        today = datetime.now().date().isoformat()
        return (
            subscription.alert_date != today
            or subscription.daily_alert_count < daily_limit
        )

    def record_alert_sent(self, session_id: str, product_id: str) -> None:
        """Increment the successfully sent alert count for the current day."""
        today = datetime.now().date().isoformat()
        self._connection.execute(
            """
            UPDATE subscriptions
            SET alert_date = ?,
                daily_alert_count = CASE
                    WHEN alert_date = ? THEN daily_alert_count + 1
                    ELSE 1
                END
            WHERE session_id = ? AND product_id = ?
            """,
            (today, today, session_id, product_id),
        )
        self._connection.commit()

    @staticmethod
    def _to_subscription(row: sqlite3.Row) -> Subscription:
        return Subscription(
            session_id=row["session_id"],
            product_id=row["product_id"],
            product_title=row["product_title"],
            original_price=row["subscribe_price"],
            last_checked_price=row["last_checked_price"],
            subscribe_time=row["subscribe_time"],
            alert_date=row["alert_date"],
            daily_alert_count=row["daily_alert_count"],
        )
