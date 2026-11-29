"""
Hotel Service Database Layer.
Manages SQLite persistence for hotel reservations via aiosqlite.
"""

import os
from pathlib import Path
from typing import Any, Dict, List, Optional
import aiosqlite
from models import HotelBookingStatus


DEFAULT_DB_PATH = os.getenv(
    'HOTEL_DB_PATH',
    str(Path(__file__).resolve().parent / 'hotel.db'),
)

CREATE_HOTEL_TABLE_SQL = '''
CREATE TABLE IF NOT EXISTS hotel_bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id TEXT UNIQUE NOT NULL,
    customer_id TEXT NOT NULL,
    hotel_name TEXT NOT NULL,
    price REAL NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
'''


class HotelDatabase:
    """Manages SQLite operations for hotel reservations."""

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path

    async def init_db(self) -> None:
        """Initializes the database schema."""
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
            await db.execute('PRAGMA journal_mode=WAL')
            await db.execute('PRAGMA busy_timeout=5000')
            await db.execute(CREATE_HOTEL_TABLE_SQL)
            await db.commit()

    async def create_reservation(
        self,
        booking_id: str,
        customer_id: str,
        hotel_name: str,
        price: float,
        status: HotelBookingStatus = HotelBookingStatus.RESERVED,
    ) -> Dict[str, Any]:
        """Creates a new hotel reservation."""
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
            db.row_factory = aiosqlite.Row
            await db.execute('PRAGMA busy_timeout=5000')

            cursor = await db.execute(
                '''
                INSERT INTO hotel_bookings (booking_id, customer_id, hotel_name, price, status)
                VALUES (?, ?, ?, ?, ?)
                ''',
                (booking_id, customer_id, hotel_name, price, status.value),
            )
            await db.commit()

            inserted_id = cursor.lastrowid
            async with db.execute(
                'SELECT id, booking_id, customer_id, hotel_name, price, status, created_at FROM hotel_bookings WHERE id = ?',
                (inserted_id,),
            ) as select_cursor:
                row = await select_cursor.fetchone()
                return dict(row) if row else {}

    async def get_reservation(self, booking_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a reservation by booking_id."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row

            async with db.execute(
                'SELECT id, booking_id, customer_id, hotel_name, price, status, created_at FROM hotel_bookings WHERE booking_id = ?',
                (booking_id,),
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def update_status(
        self,
        booking_id: str,
        status: HotelBookingStatus,
    ) -> Optional[Dict[str, Any]]:
        """Updates the status of an existing reservation."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row

            await db.execute(
                'UPDATE hotel_bookings SET status = ? WHERE booking_id = ?',
                (status.value, booking_id),
            )
            await db.commit()

            return await self.get_reservation(booking_id)

    async def update_status_atomic(
        self,
        booking_id: str,
        from_status: HotelBookingStatus,
        to_status: HotelBookingStatus,
    ) -> bool:
        """Atomically transitions status from from_status to to_status (Compare-and-Swap)."""
        async with aiosqlite.connect(self.db_path, timeout=10.0) as db:
            await db.execute('PRAGMA busy_timeout=5000')
            cursor = await db.execute(
                '''
                UPDATE hotel_bookings
                SET status = ?
                WHERE booking_id = ? AND status = ?
                ''',
                (to_status.value, booking_id, from_status.value),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def list_reservations(self) -> List[Dict[str, Any]]:
        """Returns all hotel reservations."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row

            async with db.execute(
                'SELECT id, booking_id, customer_id, hotel_name, price, status, created_at FROM hotel_bookings ORDER BY id DESC'
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]


db_instance = HotelDatabase()
