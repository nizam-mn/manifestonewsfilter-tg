"""Unit tests for SQLite persistent storage, deduplication, and restarts."""

from pathlib import Path
import pytest
from database import Database

TEST_DATA_DIR = Path("data/test_runs")
TEST_DATA_DIR.mkdir(parents=True, exist_ok=True)


@pytest.fixture
def temp_db():
    """Create a temporary database instance inside workspace data directory."""
    db_file = TEST_DATA_DIR / "test_newsbot.db"
    for ext in ("", "-wal", "-shm", "-journal"):
        f = Path(f"{db_file}{ext}")
        if f.exists():
            try:
                f.unlink()
            except OSError:
                pass

    db = Database(db_file)
    yield db

    for ext in ("", "-wal", "-shm", "-journal"):
        f = Path(f"{db_file}{ext}")
        if f.exists():
            try:
                f.unlink()
            except OSError:
                pass


@pytest.mark.asyncio
async def test_database_initialization(temp_db: Database):
    """Test creating tables, indexes, and WAL mode."""
    await temp_db.init_db()
    assert temp_db.db_path.exists()

    stats = await temp_db.get_statistics()
    assert stats["total_records"] == 0
    assert stats["total_delivered"] == 0


@pytest.mark.asyncio
async def test_duplicate_document_detection(temp_db: Database):
    """Verify that a document delivered once is detected as duplicate."""
    await temp_db.init_db()

    file_unique_id = "unique_pdf_file_abc123"
    edition_id = "morning_edition"

    # Initially not processed
    is_dup_before = await temp_db.is_already_processed(
        file_unique_id=file_unique_id,
        edition_id=edition_id,
        source_chat_id=-1001111111111,
        source_message_id=101,
        allow_cross_source=False,
    )
    assert is_dup_before is False

    # Record delivery
    await temp_db.record_delivery(
        file_unique_id=file_unique_id,
        source_chat_id=-1001111111111,
        source_message_id=101,
        destination_chat_id=99999999,
        edition_id=edition_id,
        edition_name="Morning Edition",
        filename="morning_news.pdf",
        file_size=1024000,
        status="DELIVERED",
    )

    # Now duplicate check should return True
    is_dup_after = await temp_db.is_already_processed(
        file_unique_id=file_unique_id,
        edition_id=edition_id,
        source_chat_id=-1001111111111,
        source_message_id=101,
        allow_cross_source=False,
    )
    assert is_dup_after is True


@pytest.mark.asyncio
async def test_cross_source_duplicate_behavior(temp_db: Database):
    """Test allow_cross_source=False vs allow_cross_source=True."""
    await temp_db.init_db()

    file_unique_id = "same_newspaper_in_both_groups"
    edition_id = "city_edition"
    group_1_id = -1001111111111
    group_2_id = -1002222222222

    # Record delivery from Group 1
    await temp_db.record_delivery(
        file_unique_id=file_unique_id,
        source_chat_id=group_1_id,
        source_message_id=201,
        destination_chat_id=99999999,
        edition_id=edition_id,
        edition_name="City Edition",
        filename="city.pdf",
        file_size=500000,
        status="DELIVERED",
    )

    # Case A: Default behavior (allow_cross_source=False) -> Disallows duplicate from Group 2
    is_dup_blocked = await temp_db.is_already_processed(
        file_unique_id=file_unique_id,
        edition_id=edition_id,
        source_chat_id=group_2_id,
        source_message_id=305,
        allow_cross_source=False,
    )
    assert is_dup_blocked is True

    # Case B: allow_cross_source=True -> Allows delivery from Group 2
    is_dup_allowed = await temp_db.is_already_processed(
        file_unique_id=file_unique_id,
        edition_id=edition_id,
        source_chat_id=group_2_id,
        source_message_id=305,
        allow_cross_source=True,
    )
    assert is_dup_allowed is False


@pytest.mark.asyncio
async def test_database_persistence_after_restart():
    """Verify that records persist across bot restarts with fresh Database instance."""
    db_file = TEST_DATA_DIR / "persistent_newsbot.db"
    for ext in ("", "-wal", "-shm", "-journal"):
        f = Path(f"{db_file}{ext}")
        if f.exists():
            try:
                f.unlink()
            except OSError:
                pass

    try:
        # Instance 1: write data
        db1 = Database(db_file)
        await db1.init_db()
        await db1.record_delivery(
            file_unique_id="persisted_file_xyz",
            source_chat_id=-1001111111111,
            source_message_id=50,
            destination_chat_id=99999999,
            edition_id="persisted_edition",
            edition_name="Persisted Edition",
            filename="persistent.pdf",
            file_size=2048,
            status="DELIVERED",
        )

        # Instance 2: simulate bot reboot / new process
        db2 = Database(db_file)
        await db2.init_db()

        # Verify duplicate is detected
        is_dup = await db2.is_already_processed(
            file_unique_id="persisted_file_xyz",
            edition_id="persisted_edition",
            source_chat_id=-1001111111111,
            source_message_id=50,
        )
        assert is_dup is True

        # Verify recent deliveries
        recent = await db2.get_recent_deliveries(limit=5)
        assert len(recent) == 1
        assert recent[0]["filename"] == "persistent.pdf"
        assert recent[0]["status"] == "DELIVERED"
    finally:
        for ext in ("", "-wal", "-shm", "-journal"):
            f = Path(f"{db_file}{ext}")
            if f.exists():
                try:
                    f.unlink()
                except OSError:
                    pass


@pytest.mark.asyncio
async def test_recent_deliveries_and_statistics(temp_db: Database):
    """Verify statistics aggregation and ordering of recent items."""
    await temp_db.init_db()

    # Insert 3 delivered and 1 failed
    for i in range(1, 4):
        await temp_db.record_delivery(
            file_unique_id=f"file_{i}",
            source_chat_id=-1001111111111,
            source_message_id=100 + i,
            destination_chat_id=99999999,
            edition_id=f"edition_{i}",
            edition_name=f"Edition {i}",
            filename=f"file_{i}.pdf",
            file_size=1000 * i,
            status="DELIVERED",
        )

    await temp_db.record_delivery(
        file_unique_id="failed_file",
        source_chat_id=-1001111111111,
        source_message_id=999,
        destination_chat_id=99999999,
        edition_id="edition_fail",
        edition_name="Failed Edition",
        filename="corrupted.pdf",
        file_size=500,
        status="FAILED",
        error_message="Network timeout during delivery",
    )

    stats = await temp_db.get_statistics()
    assert stats["total_records"] == 4
    assert stats["total_delivered"] == 3
    assert stats["total_failed"] == 1
    assert stats["delivered_today"] == 3

    recent = await temp_db.get_recent_deliveries(limit=2)
    assert len(recent) == 2
    assert recent[0]["filename"] == "file_3.pdf"
    assert recent[1]["filename"] == "file_2.pdf"
