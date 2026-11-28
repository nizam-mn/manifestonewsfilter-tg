"""Telegram bot message and command handlers for newspaper filtering and management."""

from datetime import datetime, timezone
import functools
import html
import logging
from typing import Callable, Coroutine, Any, Optional

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import AppConfig, save_editions_config
from database import Database
from filters import FilterEngine, is_pdf
from telegram_service import TelegramDeliveryService

logger = logging.getLogger("newsbot")


def owner_only(func: Callable[..., Coroutine[Any, Any, Any]]) -> Callable[..., Coroutine[Any, Any, Any]]:
    """Decorator ensuring only the configured bot owner can execute administrative commands."""

    @functools.wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args: Any, **kwargs: Any) -> Any:
        app_config: AppConfig = context.bot_data["config"]
        user = update.effective_user
        if not user or user.id != app_config.owner_telegram_id:
            logger.warning(
                "Unauthorized access attempt to '%s' by user %s (id: %s)",
                func.__name__,
                user.full_name if user else "Unknown",
                user.id if user else "None",
            )
            if update.effective_message:
                await update.effective_message.reply_text(
                    "⛔ Access Denied: You are not authorized to execute administrative commands on this bot."
                )
            return None
        return await func(update, context, *args, **kwargs)

    return wrapper


def _get_source_label(chat_id: int, config: AppConfig, chat_title: Optional[str] = None) -> str:
    """Return a human-friendly label for a source group."""
    if chat_id == config.source_group_1_id:
        base = "Source Group 1"
    elif chat_id == config.source_group_2_id:
        base = "Source Group 2"
    else:
        base = f"Source Group ({chat_id})"

    if chat_title:
        return f"{base} ({chat_title})"
    return base


async def handle_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command - Display welcome message and bot overview."""
    user = update.effective_user
    greeting = f"Hello, {user.first_name}!" if user else "Hello!"
    text = (
        f"👋 <b>{greeting}</b>\n\n"
        "Welcome to the <b>Telegram Newspaper Edition Filter Bot</b>.\n\n"
        "<b>What I do:</b>\n"
        "• Monitor configured Telegram source groups 24/7.\n"
        "• Automatically detect daily newspaper PDF uploads.\n"
        "• Match filenames and captions against your required edition patterns.\n"
        "• Instantly forward matched editions to your personal chat.\n"
        "• Prevent duplicate deliveries using persistent SQLite storage.\n\n"
        "Type /help to see all available commands."
    )
    if update.effective_message:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


async def handle_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /help command - Display command list and instructions."""
    text = (
        "📖 <b>Newspaper Filter Bot - Help & Commands</b>\n\n"
        "<b>General Commands:</b>\n"
        "/start - Welcome message and bot overview\n"
        "/help - Show this command reference\n"
        "/edition or /editions - View all configured editions & toggle status\n"
        "/groups - View monitored source groups\n\n"
        "<b>Administrative Commands (Owner Only):</b>\n"
        "/status - System uptime, group reachability, and delivery statistics\n"
        "/recent - View list of recently delivered newspaper editions\n"
        "/toggle &lt;name_or_id&gt; - Enable or disable a specific edition pattern\n"
        "/test - Verify destination chat access and configuration\n\n"
        "<b>How it works:</b>\n"
        "The bot continuously listens in source groups. When a PDF arrives matching your "
        "active rules in <code>editions.json</code>, it is immediately copied to your "
        "destination chat without unnecessary re-downloading."
    )
    if update.effective_message:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


@owner_only
async def handle_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /status command - Display system health, stats, and group status."""
    config: AppConfig = context.bot_data["config"]
    db: Database = context.bot_data["database"]
    engine: FilterEngine = context.bot_data["filter_engine"]

    stats = await db.get_statistics()
    enabled_count = sum(1 for r in engine.rules if r.enabled)
    total_rules = len(engine.rules)

    last_delivery = stats.get("last_delivery_at")
    last_delivery_str = (
        str(last_delivery)[:19] if last_delivery else "None yet"
    )

    text = (
        "📊 <b>Bot Status & Statistics</b>\n\n"
        f"<b>Status:</b> 🟢 Running (Active)\n"
        f"<b>Monitored Groups:</b> {len(config.all_source_group_ids)}\n"
        f"<b>Active Editions:</b> {enabled_count} of {total_rules} enabled\n"
        f"<b>Cross-Source Duplicates:</b> {'Allowed' if config.allow_duplicate_across_sources else 'Blocked'}\n\n"
        "<b>Delivery Metrics:</b>\n"
        f"• Delivered Today: <b>{stats.get('delivered_today', 0)}</b>\n"
        f"• Total Delivered: <b>{stats.get('total_delivered', 0)}</b>\n"
        f"• Total Failed: <b>{stats.get('total_failed', 0)}</b>\n"
        f"• Last Delivery: <code>{last_delivery_str}</code>\n"
    )
    if update.effective_message:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


async def handle_editions(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /edition or /editions command - List configured edition rules."""
    engine: FilterEngine = context.bot_data["filter_engine"]
    rules = engine.rules

    if not rules:
        if update.effective_message:
            await update.effective_message.reply_text("ℹ️ No editions configured yet in editions.json.")
        return

    lines = ["📰 <b>Configured Newspaper Editions:</b>\n"]
    for idx, rule in enumerate(rules, 1):
        status_icon = "🟢 [ON]" if rule.enabled else "🔴 [OFF]"
        pats = ", ".join(f"<code>{html.escape(p)}</code>" for p in rule.patterns[:3])
        if len(rule.patterns) > 3:
            pats += f" (+{len(rule.patterns) - 3} more)"

        lines.append(
            f"<b>{idx}. {html.escape(rule.name)}</b> {status_icon}\n"
            f"   • ID: <code>{html.escape(rule.id)}</code>\n"
            f"   • Match: {rule.match_type.upper()} (Priority: {rule.priority})\n"
            f"   • Patterns: {pats}\n"
        )

    lines.append(
        "<i>Use /toggle &lt;id&gt; (Owner only) to enable or disable any edition.</i>"
    )
    if update.effective_message:
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def handle_groups(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /groups command - Display monitored source groups."""
    config: AppConfig = context.bot_data["config"]
    lines = [
        "👥 <b>Configured Source Groups:</b>\n",
        f"1. <b>Source Group 1:</b> <code>{config.source_group_1_id}</code>",
        f"2. <b>Source Group 2:</b> <code>{config.source_group_2_id}</code>",
    ]
    for idx, grp_id in enumerate(config.additional_source_group_ids, 3):
        lines.append(f"{idx}. <b>Additional Group:</b> <code>{grp_id}</code>")

    lines.append(f"\n<b>Destination Chat ID:</b> <code>{config.destination_chat_id}</code>")
    if update.effective_message:
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


@owner_only
async def handle_recent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /recent command - Show recently delivered PDF editions."""
    db: Database = context.bot_data["database"]
    recent = await db.get_recent_deliveries(limit=10)

    if not recent:
        if update.effective_message:
            await update.effective_message.reply_text("ℹ️ No PDF deliveries recorded yet.")
        return

    lines = ["📥 <b>Recently Delivered Editions (Last 10):</b>\n"]
    for idx, item in enumerate(recent, 1):
        ts = str(item.get("created_at", ""))[:19]
        fname = html.escape(item.get("filename") or "Unknown filename")
        edition = html.escape(item.get("edition_name") or "Unknown edition")
        lines.append(
            f"<b>{idx}. {edition}</b>\n"
            f"   • File: <code>{fname}</code>\n"
            f"   • Time: {ts} UTC\n"
        )

    if update.effective_message:
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


@owner_only
async def handle_test(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /test command - Verify destination chat access and bot configuration."""
    config: AppConfig = context.bot_data["config"]
    delivery_service: TelegramDeliveryService = context.bot_data["delivery_service"]

    if update.effective_message:
        await update.effective_message.reply_text("🔄 Testing configuration and chat reachability...")

    # Check destination chat reachability
    ok, dest_status = await delivery_service.verify_chat_access(config.destination_chat_id)

    # Check source groups reachability
    src1_ok, src1_status = await delivery_service.verify_chat_access(config.source_group_1_id)
    src2_ok, src2_status = await delivery_service.verify_chat_access(config.source_group_2_id)

    report = (
        "🧪 <b>Configuration Test Report</b>\n\n"
        f"<b>Destination Chat ({config.destination_chat_id}):</b>\n"
        f"{'✅' if ok else '❌'} {html.escape(dest_status)}\n\n"
        f"<b>Source Group 1 ({config.source_group_1_id}):</b>\n"
        f"{'✅' if src1_ok else '⚠️'} {html.escape(src1_status)}\n\n"
        f"<b>Source Group 2 ({config.source_group_2_id}):</b>\n"
        f"{'✅' if src2_ok else '⚠️'} {html.escape(src2_status)}\n\n"
        "<i>Note: If a source group shows inaccessible, ensure the bot is added to the group "
        "and has permission to view messages.</i>"
    )

    if update.effective_message:
        await update.effective_message.reply_text(report, parse_mode=ParseMode.HTML)


@owner_only
async def handle_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /toggle <name_or_id> command - Toggle an edition rule on/off."""
    config: AppConfig = context.bot_data["config"]
    engine: FilterEngine = context.bot_data["filter_engine"]

    if not context.args:
        if update.effective_message:
            await update.effective_message.reply_text(
                "⚠️ Usage: <code>/toggle &lt;edition_id_or_name&gt;</code>\n"
                "Example: <code>/toggle morning_national</code>",
                parse_mode=ParseMode.HTML,
            )
        return

    target = " ".join(context.args).strip().lower()
    matched_rule = None

    for rule in engine.rules:
        if rule.id.lower() == target or rule.name.lower() == target:
            matched_rule = rule
            break

    if not matched_rule:
        if update.effective_message:
            await update.effective_message.reply_text(
                f"❌ Edition matching '{html.escape(target)}' not found. Use /edition to list valid IDs."
            )
        return

    # Toggle state
    matched_rule.enabled = not matched_rule.enabled
    new_status = "ENABLED 🟢" if matched_rule.enabled else "DISABLED 🔴"

    # Save changes to editions.json
    try:
        save_editions_config(config.editions_config_path, engine.rules)
        engine.load_rules(engine.rules)  # refresh cached state
        logger.info("Toggled edition '%s' to enabled=%s", matched_rule.id, matched_rule.enabled)
        if update.effective_message:
            await update.effective_message.reply_text(
                f"✅ Edition <b>{html.escape(matched_rule.name)}</b> is now <b>{new_status}</b>.",
                parse_mode=ParseMode.HTML,
            )
    except Exception as e:
        logger.error("Failed to persist toggled edition state: %s", e)
        if update.effective_message:
            await update.effective_message.reply_text(f"❌ Failed to save configuration: {e}")


async def handle_document_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handle newly posted messages containing document attachments.

    Verifies source group, filters PDF documents against edition patterns,
    performs duplicate checks, and delivers matched files.
    """
    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat or not message.document:
        return

    config: AppConfig = context.bot_data["config"]

    # Filter: Only process messages coming from configured source groups
    if chat.id not in config.all_source_group_ids:
        logger.debug("Ignoring document from non-source chat %s", chat.id)
        return

    doc = message.document
    filename = doc.file_name or ""
    mime_type = doc.mime_type or ""
    caption = message.caption or ""

    # Filter: Verify document is a PDF
    if not is_pdf(filename, mime_type):
        logger.debug(
            "Ignored non-PDF document in chat %s: filename='%s', mime='%s'",
            chat.id,
            filename,
            mime_type,
        )
        return

    engine: FilterEngine = context.bot_data["filter_engine"]
    db: Database = context.bot_data["database"]
    delivery_service: TelegramDeliveryService = context.bot_data["delivery_service"]

    # Evaluate matching rules
    match = engine.match(filename=filename, caption=caption, source_chat_id=chat.id)
    if not match:
        logger.debug(
            "Document '%s' did not match any active edition rules.",
            filename or "[No filename]",
        )
        return

    logger.info(
        "Match found! File '%s' matched edition '%s' via %s (pattern: '%s')",
        filename,
        match.edition.name,
        match.matched_on,
        match.matched_pattern,
    )

    # Check for duplicate delivery
    file_unique_id = doc.file_unique_id
    is_duplicate = await db.is_already_processed(
        file_unique_id=file_unique_id,
        edition_id=match.edition.id,
        source_chat_id=chat.id,
        source_message_id=message.message_id,
        allow_cross_source=config.allow_duplicate_across_sources,
    )

    if is_duplicate:
        logger.info(
            "Duplicate ignored: Edition '%s' (file_unique_id: %s) already delivered.",
            match.edition.name,
            file_unique_id,
        )
        return

    source_label = _get_source_label(chat.id, config, chat.title)

    # Deliver PDF to destination chat
    success, delivered_msg_id, error_msg = await delivery_service.copy_pdf(
        source_chat_id=chat.id,
        source_message_id=message.message_id,
        destination_chat_id=config.destination_chat_id,
        file_id=doc.file_id,
        edition_name=match.edition.name,
        source_label=source_label,
        filename=filename,
    )

    status = "DELIVERED" if success else "FAILED"

    # Persist delivery record to database
    try:
        await db.record_delivery(
            file_unique_id=file_unique_id,
            source_chat_id=chat.id,
            source_message_id=message.message_id,
            destination_chat_id=config.destination_chat_id,
            edition_id=match.edition.id,
            edition_name=match.edition.name,
            filename=filename,
            file_size=doc.file_size,
            status=status,
            error_message=error_msg,
        )
    except Exception as db_err:
        logger.error("Failed to record delivery in database: %s", db_err, exc_info=True)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Global error handler for uncaught exceptions in bot handlers."""
    logger.error("Exception while handling an update: %s", context.error, exc_info=context.error)

