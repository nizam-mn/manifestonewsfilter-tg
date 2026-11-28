"""SQLite database layer for persistent duplicate prevention and delivery tracking."""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any, Dict, Generator, List, Optional


class Database:
    """Thread-safe SQLite manager for document tracking and deduplication."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._ensure_directory()

    def _ensure_directory(self) -> None:
        """Create parent directory for database if it does not exist."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _get_connection(self) -> Generator[sqlite3.Connection, None, None]:
        """Establish connection with WAL mode and fast busy timeout, ensuring proper cleanup."""
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=10.0,
            detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
        )
        conn.row_factory = sqlite3.Row
        try:
            # Enable Write-Ahead Logging for concurrency and durability
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            yield conn
        finally:
            conn.close()

    async def init_db(self) -> None:
        """Initialize database tables and indexes."""
        self._init_db_sync()

    def _init_db_sync(self) -> None:
        """Synchronous table creation routine."""
        with self._get_connection() as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS processed_documents (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        file_unique_id TEXT NOT NULL,
                        source_chat_id INTEGER NOT NULL,
                        source_message_id INTEGER NOT NULL,
                        destination_chat_id INTEGER,
                        edition_id TEXT NOT NULL,
                        edition_name TEXT NOT NULL,
                        filename TEXT,
                        file_size INTEGER,
                        status TEXT NOT NULL,
                        error_message TEXT,
                        created_at TIMESTAMP NOT NULL
                    );
                    """
                )
                # Create indexes for fast deduplication lookups
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_file_edition 
                    ON processed_documents (file_unique_id, edition_id, status);
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_source_msg 
                    ON processed_documents (source_chat_id, source_message_id);
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_file_source_chat
                    ON processed_documents (file_unique_id, source_chat_id, status);
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_created_at 
                    ON processed_documents (created_at DESC);
                    """
                )

    async def is_already_processed(
        self,
        file_unique_id: str,
        edition_id: str,
        source_chat_id: int,
        source_message_id: int,
        allow_cross_source: bool = False,
    ) -> bool:
        """
        Check whether this document was already successfully delivered.

        If allow_cross_source is False:
            Returns True if file_unique_id was already delivered for this edition from ANY group.
        If allow_cross_source is True:
            Returns True only if file_unique_id was already delivered from THIS source group.
        Also returns True if the exact source message was already processed successfully.
        """
        return self._is_already_processed_sync(
            file_unique_id,
            edition_id,
            source_chat_id,
            source_message_id,
            allow_cross_source,
        )

    def _is_already_processed_sync(
        self,
        file_unique_id: str,
        edition_id: str,
        source_chat_id: int,
        source_message_id: int,
        allow_cross_source: bool,
    ) -> bool:
        with self._get_connection() as conn:
            # Check 1: Exact message already successfully delivered
            cursor = conn.execute(
                """
                SELECT 1 FROM processed_documents
                WHERE source_chat_id = ? AND source_message_id = ? AND status = 'DELIVERED'
                LIMIT 1;
                """,
                (source_chat_id, source_message_id),
            )
            if cursor.fetchone():
                return True

            # Check 2: Unique file ID deduplication
            if allow_cross_source:
                # Disallow duplicates only from the same source group
                cursor = conn.execute(
                    """
                    SELECT 1 FROM processed_documents
                    WHERE file_unique_id = ? 
                      AND edition_id = ? 
                      AND source_chat_id = ?
                      AND status = 'DELIVERED'
                    LIMIT 1;
                    """,
                    (file_unique_id, edition_id, source_chat_id),
                )
            else:
                # Global deduplication across all source groups
                cursor = conn.execute(
                    """
                    SELECT 1 FROM processed_documents
                    WHERE file_unique_id = ? 
                      AND edition_id = ? 
                      AND status = 'DELIVERED'
                    LIMIT 1;
                    """,
                    (file_unique_id, edition_id),
                )

            return cursor.fetchone() is not None

    async def record_delivery(
        self,
        file_unique_id: str,
        source_chat_id: int,
        source_message_id: int,
        destination_chat_id: int,
        edition_id: str,
        edition_name: str,
        filename: Optional[str],
        file_size: Optional[int],
        status: str,
        error_message: Optional[str] = None,
    ) -> int:
        """Insert a document processing record and return its row ID."""
        return self._record_delivery_sync(
            file_unique_id,
            source_chat_id,
            source_message_id,
            destination_chat_id,
            edition_id,
            edition_name,
            filename,
            file_size,
            status,
            error_message,
        )

    def _record_delivery_sync(
        self,
        file_unique_id: str,
        source_chat_id: int,
        source_message_id: int,
        destination_chat_id: int,
        edition_id: str,
        edition_name: str,
        filename: Optional[str],
        file_size: Optional[int],
        status: str,
        error_message: Optional[str],
    ) -> int:
        with self._get_connection() as conn:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO processed_documents (
                        file_unique_id,
                        source_chat_id,
                        source_message_id,
                        destination_chat_id,
                        edition_id,
                        edition_name,
                        filename,
                        file_size,
                        status,
                        error_message,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        file_unique_id,
                        source_chat_id,
                        source_message_id,
                        destination_chat_id,
                        edition_id,
                        edition_name,
                        filename,
                        file_size,
                        status,
                        error_message,
                        datetime.now(timezone.utc),
                    ),
                )
                return cursor.lastrowid or 0

    async def get_recent_deliveries(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Fetch list of most recent delivered documents."""
        return self._get_recent_deliveries_sync(limit)

    def _get_recent_deliveries_sync(self, limit: int) -> List[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT 
                    id,
                    file_unique_id,
                    source_chat_id,
                    source_message_id,
                    destination_chat_id,
                    edition_name,
                    filename,
                    file_size,
                    status,
                    created_at
                FROM processed_documents
                WHERE status = 'DELIVERED'
                ORDER BY created_at DESC
                LIMIT ?;
                """,
                (limit,),
            )
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    async def get_statistics(self) -> Dict[str, Any]:
        """Fetch processing and delivery statistics for status dashboard."""
        return self._get_statistics_sync()

    def _get_statistics_sync(self) -> Dict[str, Any]:
        with self._get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_records,
                    SUM(CASE WHEN status = 'DELIVERED' THEN 1 ELSE 0 END) AS total_delivered,
                    SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END) AS total_failed,
                    SUM(CASE WHEN status = 'DELIVERED' AND DATE(created_at) = DATE('now') THEN 1 ELSE 0 END) AS delivered_today,
                    MAX(CASE WHEN status = 'DELIVERED' THEN created_at ELSE NULL END) AS last_delivery_at
                FROM processed_documents;
                """
            )
            row = cursor.fetchone()
            if not row:
                return {
                    "total_records": 0,
                    "total_delivered": 0,
                    "total_failed": 0,
                    "delivered_today": 0,
                    "last_delivery_at": None,
                }
            return {
                "total_records": row["total_records"] or 0,
                "total_delivered": row["total_delivered"] or 0,
                "total_failed": row["total_failed"] or 0,
                "delivered_today": row["delivered_today"] or 0,
                "last_delivery_at": row["last_delivery_at"],
            }
