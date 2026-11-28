"""Unit tests for Telegram bot message handlers, administrative commands, and API error handling."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from telegram import Chat, Document, Message, Update, User
from telegram.error import NetworkError, RetryAfter, TelegramError, TimedOut

from config import AppConfig, EditionRule
from database import Database
from filters import FilterEngine
from handlers import (
    handle_document_message,
    handle_editions,
    handle_groups,
    handle_help,
    handle_recent,
    handle_start,
    handle_status,
    handle_test,
    handle_toggle,
)
from telegram_service import TelegramDeliveryService, format_delivery_caption


TEST_DATA_DIR = Path("data/test_runs")
TEST_DATA_DIR.mkdir(parents=True, exist_ok=True)


@pytest.fixture
def mock_app_config():
    """Fixture providing a mock AppConfig instance."""
    return AppConfig(
        bot_token="123456789:ABCDEF_mock_token_for_testing_only_12345",
        owner_telegram_id=999000,
        source_group_1_id=-1001111111111,
        source_group_2_id=-1002222222222,
        destination_chat_id=888000,
        additional_source_group_ids=[-1003333333333],
        database_path=TEST_DATA_DIR / "test_handlers.db",
        editions_config_path=TEST_DATA_DIR / "editions_test.json",
        allow_duplicate_across_sources=False,
    )


@pytest.fixture
async def mock_context(mock_app_config: AppConfig):
    """Fixture providing a mock telegram context populated with bot_data."""
    # Clean up any leftover db file
    for ext in ("", "-wal", "-shm", "-journal"):
        f = Path(f"{mock_app_config.database_path}{ext}")
        if f.exists():
            try:
                f.unlink()
            except OSError:
                pass
    db = Database(mock_app_config.database_path)
    await db.init_db()

    rule1 = EditionRule(
        id="hindustan_delhi",
        name="Hindustan Times Delhi",
        enabled=True,
        match_type="partial",
        patterns=["HT_DELHI"],
        priority=10,
    )
    rule2 = EditionRule(
        id="mint_national",
        name="Mint National",
        enabled=True,
        match_type="exact",
        patterns=["Mint_National.pdf"],
        priority=5,
    )
    filter_engine = FilterEngine([rule1, rule2])

    mock_bot = MagicMock()
    mock_bot.copy_message = AsyncMock(return_value=MagicMock(message_id=777))
    mock_bot.send_document = AsyncMock(return_value=MagicMock(message_id=888))
    mock_bot.get_chat = AsyncMock(return_value=MagicMock(title="Destination Channel", type="channel"))

    delivery_service = TelegramDeliveryService(bot=mock_bot)

    context = MagicMock()
    context.bot_data = {
        "config": mock_app_config,
        "database": db,
        "filter_engine": filter_engine,
        "delivery_service": delivery_service,
    }
    context.args = []
    return context


def create_mock_update(
    chat_id: int,
    user_id: int = 999000,
    filename: str = "HT_DELHI_2026.pdf",
    mime_type: str = "application/pdf",
    caption: str = "",
    message_id: int = 1001,
    file_unique_id: str = "file_uniq_1",
) -> Update:
    """Helper creating a simulated Telegram Update with a Document attachment."""
    update = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.first_name = "TestOwner"
    user.full_name = "Test Owner"

    chat = MagicMock(spec=Chat)
    chat.id = chat_id
    chat.title = f"Group {chat_id}"

    doc = MagicMock(spec=Document)
    doc.file_name = filename
    doc.mime_type = mime_type
    doc.file_id = f"fid_{file_unique_id}"
    doc.file_unique_id = file_unique_id
    doc.file_size = 2048000

    msg = MagicMock(spec=Message)
    msg.message_id = message_id
    msg.document = doc
    msg.caption = caption
    msg.reply_text = AsyncMock()

    update.effective_user = user
    update.effective_chat = chat
    update.effective_message = msg
    return update


@pytest.mark.asyncio
async def test_document_from_non_source_group_ignored(mock_context):
    """Verify documents from unauthorized or non-source groups are discarded."""
    context = mock_context
    delivery_mock: AsyncMock = context.bot_data["delivery_service"].bot.copy_message

    update = create_mock_update(chat_id=-1009999999999)  # Not in source groups
    await handle_document_message(update, context)

    delivery_mock.assert_not_called()


@pytest.mark.asyncio
async def test_non_pdf_document_ignored(mock_context):
    """Verify non-PDF documents (e.g., zip or docx) in source group are ignored."""
    context = mock_context
    delivery_mock: AsyncMock = context.bot_data["delivery_service"].bot.copy_message

    update = create_mock_update(
        chat_id=-1001111111111,
        filename="notes.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    await handle_document_message(update, context)

    delivery_mock.assert_not_called()


@pytest.mark.asyncio
async def test_unmatched_pdf_ignored(mock_context):
    """Verify PDFs that do not match any configured edition are ignored without notification."""
    context = mock_context
    delivery_mock: AsyncMock = context.bot_data["delivery_service"].bot.copy_message

    update = create_mock_update(
        chat_id=-1001111111111,
        filename="Unrelated_Book_2026.pdf",
    )
    await handle_document_message(update, context)

    delivery_mock.assert_not_called()


@pytest.mark.asyncio
async def test_matching_pdf_delivered_and_recorded(mock_context):
    """Verify matching PDF is forwarded via copy_message and recorded in DB."""
    context = mock_context
    delivery_mock: AsyncMock = context.bot_data["delivery_service"].bot.copy_message
    db: Database = context.bot_data["database"]

    update = create_mock_update(
        chat_id=-1001111111111,  # Source Group 1
        filename="HT_DELHI_18_Nov.pdf",
        message_id=2001,
        file_unique_id="ht_delhi_unique_1",
    )
    await handle_document_message(update, context)

    # Must call copy_message
    delivery_mock.assert_called_once()
    kwargs = delivery_mock.call_args.kwargs
    assert kwargs["chat_id"] == context.bot_data["config"].destination_chat_id
    assert kwargs["from_chat_id"] == -1001111111111
    assert kwargs["message_id"] == 2001
    assert "Hindustan Times Delhi" in kwargs["caption"]

    # Must be recorded in DB
    stats = await db.get_statistics()
    assert stats["total_delivered"] == 1


@pytest.mark.asyncio
async def test_duplicate_pdf_not_reforwarded(mock_context):
    """Verify duplicate deliveries are blocked."""
    context = mock_context
    delivery_mock: AsyncMock = context.bot_data["delivery_service"].bot.copy_message

    update = create_mock_update(
        chat_id=-1001111111111,
        filename="HT_DELHI_18_Nov.pdf",
        file_unique_id="same_file_id_dup",
        message_id=3001,
    )
    # First delivery
    await handle_document_message(update, context)
    assert delivery_mock.call_count == 1

    # Second arrival of same file
    update2 = create_mock_update(
        chat_id=-1002222222222,  # Arrives in Source Group 2
        filename="HT_DELHI_18_Nov.pdf",
        file_unique_id="same_file_id_dup",
        message_id=3002,
    )
    await handle_document_message(update2, context)

    # Should still only be 1 delivery
    assert delivery_mock.call_count == 1


@pytest.mark.asyncio
async def test_commands_start_help_groups_editions(mock_context):
    """Verify general information commands reply as expected."""
    context = mock_context
    update = create_mock_update(chat_id=999000)

    # /start
    await handle_start(update, context)
    update.effective_message.reply_text.assert_called()
    assert "Welcome" in update.effective_message.reply_text.call_args[0][0]

    # /help
    await handle_help(update, context)
    assert "Commands" in update.effective_message.reply_text.call_args[0][0]

    # /groups
    await handle_groups(update, context)
    assert "-1001111111111" in update.effective_message.reply_text.call_args[0][0]

    # /editions
    await handle_editions(update, context)
    assert "Hindustan Times Delhi" in update.effective_message.reply_text.call_args[0][0]


@pytest.mark.asyncio
async def test_admin_commands_authorization(mock_context):
    """Verify non-owner users cannot execute administrative commands."""
    context = mock_context
    # Non-owner user
    unauthorized_update = create_mock_update(chat_id=12345, user_id=12345)

    # /status
    await handle_status(unauthorized_update, context)
    assert "Access Denied" in unauthorized_update.effective_message.reply_text.call_args[0][0]

    # /test
    await handle_test(unauthorized_update, context)
    assert "Access Denied" in unauthorized_update.effective_message.reply_text.call_args[0][0]

    # /recent
    await handle_recent(unauthorized_update, context)
    assert "Access Denied" in unauthorized_update.effective_message.reply_text.call_args[0][0]


@pytest.mark.asyncio
async def test_admin_commands_owner_success(mock_context):
    """Verify owner can successfully execute /status, /recent, /test, and /toggle."""
    context = mock_context
    owner_update = create_mock_update(chat_id=999000, user_id=999000)

    # /status
    await handle_status(owner_update, context)
    assert "Bot Status & Statistics" in owner_update.effective_message.reply_text.call_args[0][0]

    # /test
    await handle_test(owner_update, context)
    assert "Configuration Test Report" in owner_update.effective_message.reply_text.call_args[0][0]

    # /toggle command
    context.args = ["hindustan_delhi"]
    await handle_toggle(owner_update, context)
    assert "DISABLED" in owner_update.effective_message.reply_text.call_args[0][0]


@pytest.mark.asyncio
async def test_telegram_service_retry_on_rate_limit():
    """Verify TelegramDeliveryService handles RetryAfter and retries."""
    mock_bot = MagicMock()
    # First call raises RetryAfter, second call succeeds
    mock_bot.copy_message = AsyncMock(
        side_effect=[
            RetryAfter(retry_after=0),
            MagicMock(message_id=999),
        ]
    )
    service = TelegramDeliveryService(bot=mock_bot, max_retries=3)

    success, msg_id, err = await service.copy_pdf(
        source_chat_id=-1001,
        source_message_id=10,
        destination_chat_id=200,
        file_id="fid",
        edition_name="Test Ed",
        source_label="Group 1",
        filename="test.pdf",
    )
    assert success is True
    assert msg_id == 999
    assert err is None
    assert mock_bot.copy_message.call_count == 2


@pytest.mark.asyncio
async def test_telegram_service_fallback_to_send_document():
    """Verify TelegramDeliveryService falls back to send_document when copy_message fails."""
    mock_bot = MagicMock()
    mock_bot.copy_message = AsyncMock(side_effect=TelegramError("Cannot copy protected message"))
    mock_bot.send_document = AsyncMock(return_value=MagicMock(message_id=888))

    service = TelegramDeliveryService(bot=mock_bot, max_retries=1)

    success, msg_id, err = await service.copy_pdf(
        source_chat_id=-1001,
        source_message_id=10,
        destination_chat_id=200,
        file_id="fid_123",
        edition_name="Fallback Ed",
        source_label="Group 1",
        filename="fallback.pdf",
    )
    assert success is True
    assert msg_id == 888
    mock_bot.send_document.assert_called_once()
