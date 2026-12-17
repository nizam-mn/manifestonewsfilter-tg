"""Main application entry point for Telegram Newspaper Edition Filter Userbot.

Monitors private channels your account is a member of, filters PDF editions,
and forwards matching editions to your Saved Messages or destination chat.
Includes an embedded HTTP health-check server for Render / cloud deployment.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import html
import json
import logging
import os
import sys
from typing import Dict, List, Optional, Union

from telethon import TelegramClient, events, utils
from telethon.errors import MessageNotModifiedError
from telethon.sessions import StringSession
from telethon.tl.types import (
    Channel,
    Chat,
    DocumentAttributeFilename,
    MessageMediaDocument,
)

from config import AppConfig, load_config, load_editions_config
from database import Database
from filters import FilterEngine, is_pdf
from logger import setup_logger

logger = logging.getLogger("newsbot")

def get_filename_from_message(message: events.NewMessage.Event) -> Optional[str]:
    """Extract original filename from Telethon message document attributes."""
    if not getattr(message, "document", None):
        return None

    # Try Telethon's built-in file.name attribute
    if getattr(message, "file", None) and getattr(message.file, "name", None):
        return message.file.name

    # Inspect document attributes for DocumentAttributeFilename
    for attr in getattr(message.document, "attributes", []):
        if isinstance(attr, DocumentAttributeFilename):
            return attr.file_name

    return None


IST = timezone(timedelta(hours=5, minutes=30))


def extract_newspaper_name(edition_name: str) -> str:
    """Extract uppercase newspaper name from edition label (e.g. 'The Hindu - Kochi' -> 'THE HINDU')."""
    base = edition_name.split(" - ")[0].strip() if " - " in edition_name else edition_name.strip()
    return base.upper()


def extract_edition_label(edition_name: str) -> str:
    """Extract human-friendly edition label (e.g. 'The Hindu - Kochi' -> 'Kochi edition')."""
    label = edition_name.split(" - ", 1)[1].strip() if " - " in edition_name else edition_name.strip()
    if "edition" not in label.lower():
        return f"{label} edition"
    return label


def format_daily_checklist(rules: List[object], delivered_ids: set[str], date_str: str) -> str:
    """Render the daily newspaper delivery status checklist in HTML format."""
    grouped: Dict[str, List[object]] = {}
    for rule in rules:
        if not getattr(rule, "enabled", True):
            continue
        paper = extract_newspaper_name(rule.name)
        grouped.setdefault(paper, []).append(rule)

    lines = [f"📰 <b>Newspaper Status — {html.escape(date_str)}</b>"]
    for paper, paper_rules in grouped.items():
        lines.append("")
        lines.append(f"<b>{html.escape(paper)}:-</b>")
        for rule in paper_rules:
            label = extract_edition_label(rule.name)
            mark = "✅" if rule.id in delivered_ids else "❌"
            lines.append(f"{html.escape(label)} {mark}")

    return "\n".join(lines)


def _parse_existing_checklist(text: str, rules: List[object]) -> set[str]:
    """Recover already-delivered edition IDs from an existing checklist message."""
    delivered: set[str] = set()
    current_paper: Optional[str] = None
    active_rules = [r for r in rules if getattr(r, "enabled", True)]

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.endswith(":-"):
            current_paper = line[:-2].strip().upper()
            continue
        if line.endswith("✅"):
            label_part = line[:-1].strip()
            for rule in active_rules:
                if current_paper and extract_newspaper_name(rule.name) != current_paper:
                    continue
                if extract_edition_label(rule.name).lower() == label_part.lower():
                    delivered.add(rule.id)
                    break

    return delivered


async def update_daily_checklist(
    client: TelegramClient,
    destination_entity: object,
    rules: List[object],
    checklist_state: Dict[str, object],
    newly_delivered_id: Optional[str] = None,
    newly_delivered_ids: Optional[set[str]] = None,
) -> None:
    """Post or edit today's pinned newspaper status checklist in the destination chat."""
    lock = checklist_state.get("lock")
    async def _sync() -> None:
        today_str = datetime.now(IST).strftime("%d %b %Y")
        header_prefix = f"📰 Newspaper Status — {today_str}"

        if checklist_state.get("date") != today_str:
            checklist_state["date"] = today_str
            checklist_state["message_id"] = None
            checklist_state["delivered_ids"] = set()
            checklist_state["last_text"] = None

            # Recover today's existing checklist if bot restarted
            try:
                recent = await client.get_messages(destination_entity, limit=20)
                for msg in recent:
                    msg_text = getattr(msg, "raw_text", "") or getattr(msg, "message", "") or ""
                    if msg_text.startswith(header_prefix):
                        checklist_state["message_id"] = msg.id
                        checklist_state["delivered_ids"] = _parse_existing_checklist(msg_text, rules)
                        break
            except Exception as scan_err:
                logger.debug("Checklist recovery scan skipped: %s", scan_err)

        delivered_ids: set[str] = checklist_state["delivered_ids"]  # type: ignore[assignment]
        if newly_delivered_id:
            delivered_ids.add(newly_delivered_id)
        if newly_delivered_ids:
            delivered_ids.update(newly_delivered_ids)

        if not delivered_ids:
            return

        rendered = format_daily_checklist(rules, delivered_ids, today_str)
        if checklist_state.get("last_text") == rendered:
            return

        msg_id = checklist_state.get("message_id")
        if msg_id:
            try:
                await client.edit_message(destination_entity, msg_id, rendered, parse_mode="html")
                checklist_state["last_text"] = rendered
                return
            except MessageNotModifiedError:
                checklist_state["last_text"] = rendered
                return
            except Exception as edit_err:
                logger.warning("Could not edit checklist message %s: %s. Posting a new one.", msg_id, edit_err)

        try:
            sent_msg = await client.send_message(destination_entity, rendered, parse_mode="html")
            checklist_state["message_id"] = sent_msg.id
            checklist_state["last_text"] = rendered
            try:
                await client.pin_message(destination_entity, sent_msg.id, notify=False)
            except Exception:
                pass
        except Exception as send_err:
            logger.warning("Failed to send daily checklist: %s", send_err)

    if isinstance(lock, asyncio.Lock):
        async with lock:
            await _sync()
    else:
        await _sync()


def format_delivery_caption(
    edition_name: str,
    source_label: str,
    filename: Optional[str],
) -> str:
    """Format clean notification caption attached to delivered newspaper PDF."""
    file_display = html.escape(filename) if filename else "Document.pdf"
    return (
        "📰 <b>Newspaper Edition Received</b>\n\n"
        f"<b>Edition:</b> {html.escape(edition_name)}\n"
        f"<b>Source:</b> {html.escape(source_label)}\n"
        f"<b>File:</b> {file_display}"
    )


async def start_http_health_server(port: int) -> None:
    """
    Lightweight zero-dependency HTTP health check server.
    Render, UptimeRobot, or Cron-Job pings this endpoint to keep the service alive.
    Returns a minimal 2-byte 'OK' response to avoid any response-size limits.
    """
    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            # Drain HTTP request lines/headers until empty line
            while True:
                line = await reader.readline()
                if not line or line in (b"\r\n", b"\n", b""):
                    break

            response = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/plain; charset=utf-8\r\n"
                b"Content-Length: 2\r\n"
                b"Connection: close\r\n\r\n"
                b"OK"
            )
            writer.write(response)
            await writer.drain()
        except Exception as e:
            logger.debug("HTTP ping error: %s", e)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    try:
        server = await asyncio.start_server(handle_client, "0.0.0.0", port)
        logger.info("🌐 HTTP Healthcheck Server listening on port %d (for Render / Cron-Job pings)", port)
    except Exception as e:
        logger.warning("Could not bind HTTP server on port %d: %s. Continuing...", port, e)


def normalize_target_variants(target: str) -> List[Union[int, str]]:
    """Generate all variations of a channel target (title, bare ID, -100 ID, positive 100 ID)."""
    target = target.strip()
    variants: List[Union[int, str]] = [target, target.lower()]
    clean = target.lstrip("-")

    if clean.isdigit():
        bare = clean[3:] if clean.startswith("100") and len(clean) > 5 else clean
        try:
            variants.append(int(f"-100{bare}"))
            variants.append(int(bare))
            variants.append(f"-100{bare}")
            variants.append(f"100{bare}")
            variants.append(bare)
        except ValueError:
            pass

    return variants


async def resolve_channel_entities(
    client: TelegramClient,
    targets: List[str],
) -> Dict[int, Union[Channel, Chat]]:
    """
    Resolve channel IDs or Channel Names into Telethon entity objects.
    Scans account dialogs so users can specify either numeric ID or exact channel title.
    Handles any ID format: -100..., 100..., bare ID, or title.
    """
    resolved: Dict[int, Union[Channel, Chat]] = {}
    remaining_targets = set(targets)

    # 1. Fast path: Direct entity resolution
    for target in list(remaining_targets):
        variants = normalize_target_variants(target)
        for var in variants:
            if isinstance(var, int):
                try:
                    entity = await client.get_entity(var)
                    resolved[entity.id] = entity
                    remaining_targets.remove(target)
                    logger.info("Resolved channel '%s' -> Title: '%s' (ID: %s)", target, getattr(entity, 'title', target), entity.id)
                    break
                except Exception:
                    pass

    # 2. Dialog scan: Match by title or any ID variation
    if remaining_targets:
        logger.info("Scanning your account's chats for: %s", list(remaining_targets))
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if not isinstance(entity, (Channel, Chat)):
                continue

            entity_id = entity.id
            dialog_id = dialog.id
            dialog_name_lower = dialog.name.strip().lower()

            for target in list(remaining_targets):
                target_variants = normalize_target_variants(target)
                matched = False

                for var in target_variants:
                    if isinstance(var, int) and (var == entity_id or var == dialog_id):
                        matched = True
                        break
                    elif isinstance(var, str) and (
                        var == str(entity_id)
                        or var == str(dialog_id)
                        or var == dialog_name_lower
                    ):
                        matched = True
                        break

                if matched:
                    resolved[entity.id] = entity
                    remaining_targets.remove(target)
                    logger.info("Matched channel '%s' -> Title: '%s' (ID: %s)", target, dialog.name, entity.id)
                    break

    if remaining_targets:
        logger.warning(
            "⚠️ Notice: Could not find channel(s): %s in your account. "
            "(Make sure your Telegram account has joined this channel, or check the channel name/ID).",
            list(remaining_targets),
        )

    return resolved


async def process_and_deliver_message(
    client: TelegramClient,
    message: events.NewMessage.Event,
    chat_id: int,
    source_title: str,
    filter_engine: FilterEngine,
    db: Database,
    destination_entity: object,
    allow_cross_source: bool,
    delivery_state: Optional[Dict[str, object]] = None,
    checklist_state: Optional[Dict[str, object]] = None,
    update_checklist_now: bool = True,
) -> bool:
    """Evaluate, deduplicate, and deliver a single message document."""
    if not getattr(message, "media", None):
        return False

    if not isinstance(message.media, MessageMediaDocument) or not message.document:
        return False

    filename = get_filename_from_message(message) or ""
    mime_type = getattr(message.document, "mime_type", "") or ""
    caption = message.message or message.raw_text or ""

    if not is_pdf(filename, mime_type):
        return False

    # Check match against edition rules
    match = filter_engine.match(filename=filename, caption=caption, source_chat_id=chat_id)
    if not match:
        return False

    file_unique_id = str(message.document.id)
    in_flight_key = (file_unique_id, match.edition.id)
    in_flight: Optional[set] = delivery_state.get("in_flight") if delivery_state is not None else None  # type: ignore[assignment]
    if in_flight is not None and in_flight_key in in_flight:
        return False

    is_duplicate = await db.is_already_processed(
        file_unique_id=file_unique_id,
        edition_id=match.edition.id,
        source_chat_id=chat_id,
        source_message_id=message.id,
        allow_cross_source=allow_cross_source,
    )

    if is_duplicate:
        logger.debug("Duplicate skipped: Edition '%s' (file ID: %s)", match.edition.name, file_unique_id)
        return False

    if in_flight is not None:
        in_flight.add(in_flight_key)

    logger.info(
        "Match found! Delivering '%s' (file: %s) from '%s' via %s...",
        match.edition.name,
        filename,
        source_title,
        match.matched_on,
    )

    delivery_caption = format_delivery_caption(
        edition_name=match.edition.name,
        source_label=source_title,
        filename=filename,
    )
    newspaper_name = extract_newspaper_name(match.edition.name)
    header_key = (newspaper_name, datetime.now(IST).date().isoformat())

    async def _deliver() -> tuple[bool, Optional[str]]:
        if delivery_state is not None and delivery_state.get("last_header") != header_key:
            try:
                await client.send_message(
                    destination_entity,
                    f"<b>{html.escape(newspaper_name)}</b>",
                    parse_mode="html",
                )
            except Exception as hdr_err:
                logger.warning("Failed to send newspaper header '%s': %s", newspaper_name, hdr_err)

        # Method 1: Send file with caption
        try:
            await client.send_file(
                destination_entity,
                message.media,
                caption=delivery_caption,
                parse_mode="html",
            )
            return True, None
        except Exception as err1:
            logger.warning("Direct send_file failed: %s. Attempting forward...", err1)
            # Method 2: Forward original message
            try:
                await client.forward_messages(destination_entity, message)
                await client.send_message(destination_entity, delivery_caption, parse_mode="html")
                return True, None
            except Exception as err2:
                logger.warning("Forward failed: %s. Attempting stream copy...", err2)
                temp_file = None
                try:
                    temp_file = await message.download_media(file="data/")
                    if temp_file and os.path.exists(temp_file):
                        await client.send_file(
                            destination_entity,
                            temp_file,
                            caption=delivery_caption,
                            parse_mode="html",
                        )
                        return True, None
                except Exception as err3:
                    err_msg = f"All delivery methods failed: {err1} | {err2} | {err3}"
                    logger.error(err_msg)
                    return False, err_msg
                finally:
                    if temp_file and os.path.exists(temp_file):
                        try:
                            os.remove(temp_file)
                        except OSError:
                            pass
                return False, f"Direct and forward failed: {err1} | {err2}"

    lock = delivery_state.get("lock") if delivery_state is not None else None
    if isinstance(lock, asyncio.Lock):
        async with lock:
            delivery_success, error_msg = await _deliver()
            if delivery_success and delivery_state is not None:
                delivery_state["last_header"] = header_key
    else:
        delivery_success, error_msg = await _deliver()
        if delivery_success and delivery_state is not None:
            delivery_state["last_header"] = header_key

    status = "DELIVERED" if delivery_success else "FAILED"
    try:
        await db.record_delivery(
            file_unique_id=file_unique_id,
            source_chat_id=chat_id,
            source_message_id=message.id,
            destination_chat_id=getattr(destination_entity, "user_id", 0) or 0,
            edition_id=match.edition.id,
            edition_name=match.edition.name,
            filename=filename,
            file_size=getattr(message.document, "size", 0),
            status=status,
            error_message=error_msg,
        )
    except Exception as db_err:
        logger.error("Database record error: %s", db_err)
    finally:
        if in_flight is not None:
            in_flight.discard(in_flight_key)

    if delivery_success and checklist_state is not None:
        if update_checklist_now:
            await update_daily_checklist(
                client=client,
                destination_entity=destination_entity,
                rules=filter_engine.rules,
                checklist_state=checklist_state,
                newly_delivered_id=match.edition.id,
            )
        else:
            checklist_state.setdefault("pending_ids", set()).add(match.edition.id)  # type: ignore[union-attr]

    return delivery_success


def is_message_from_today_ist(message: object, today_ist: Optional[date] = None) -> bool:
    """Return True if the Telegram message was posted today in IST (UTC+05:30)."""
    msg_dt = getattr(message, "date", None)
    if not isinstance(msg_dt, datetime):
        return False
    if msg_dt.tzinfo is None:
        msg_dt = msg_dt.replace(tzinfo=timezone.utc)
    target_date = today_ist or datetime.now(IST).date()
    return msg_dt.astimezone(IST).date() == target_date


async def catch_up_recent_messages(
    client: TelegramClient,
    channel_entities: Dict[int, Union[Channel, Chat]],
    monitored_titles: Dict[int, str],
    filter_engine: FilterEngine,
    db: Database,
    destination_entity: object,
    allow_cross_source: bool,
    delivery_state: Optional[Dict[str, object]] = None,
    checklist_state: Optional[Dict[str, object]] = None,
    limit: int = 25,
    quiet: bool = False,
) -> int:
    """Scan recent messages from each channel to catch missed or earlier editions from today (IST)."""
    if not quiet:
        logger.info("🔍 Running startup catch-up scan on today's channel messages...")
    total_caught = 0
    today_ist = datetime.now(IST).date()

    for chat_id, entity in channel_entities.items():
        source_title = monitored_titles.get(chat_id, str(chat_id))
        try:
            recent_messages = await client.get_messages(entity, limit=limit)
            for message in reversed(recent_messages):
                if not is_message_from_today_ist(message, today_ist):
                    continue
                delivered = await process_and_deliver_message(
                    client=client,
                    message=message,
                    chat_id=chat_id,
                    source_title=source_title,
                    filter_engine=filter_engine,
                    db=db,
                    destination_entity=destination_entity,
                    allow_cross_source=allow_cross_source,
                    delivery_state=delivery_state,
                    checklist_state=checklist_state,
                    update_checklist_now=False,
                )
                if delivered:
                    total_caught += 1
        except Exception as e:
            logger.warning("Catch-up scan error for '%s': %s", source_title, e)

    if total_caught > 0:
        if checklist_state is not None:
            pending: set[str] = checklist_state.pop("pending_ids", set())  # type: ignore[assignment]
            await update_daily_checklist(
                client=client,
                destination_entity=destination_entity,
                rules=filter_engine.rules,
                checklist_state=checklist_state,
                newly_delivered_ids=pending,
            )
        label = "Fallback poll" if quiet else "Startup catch-up"
        logger.info("✅ %s complete: Delivered %d missed/earlier newspaper edition(s)!", label, total_caught)
    elif not quiet:
        logger.info("Startup catch-up complete: All recent editions are already up to date.")

    return total_caught


async def poll_channels_periodically(
    client: TelegramClient,
    channel_entities: Dict[int, Union[Channel, Chat]],
    monitored_titles: Dict[int, str],
    filter_engine: FilterEngine,
    db: Database,
    destination_entity: object,
    allow_cross_source: bool,
    delivery_state: Dict[str, object],
    checklist_state: Dict[str, object],
    interval_seconds: int = 120,
    limit: int = 40,
) -> None:
    """Periodic fallback poller in case Telethon drops channel updates (e.g. PersistentTimestampOutdatedError)."""
    logger.info("🔄 Periodic fallback poller active (every %ds, last %d messages/channel)", interval_seconds, limit)
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            if not client.is_connected():
                continue
            await catch_up_recent_messages(
                client=client,
                channel_entities=channel_entities,
                monitored_titles=monitored_titles,
                filter_engine=filter_engine,
                db=db,
                destination_entity=destination_entity,
                allow_cross_source=allow_cross_source,
                delivery_state=delivery_state,
                checklist_state=checklist_state,
                limit=limit,
                quiet=True,
            )
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning("Fallback poller error: %s", e)


async def run_bot() -> None:
    """Bootstrap and execute the Telegram Userbot listener."""
    # 1. Load application configuration
    try:
        app_config: AppConfig = load_config()
    except Exception as e:
        print(f"❌ Configuration Error: {e}", file=sys.stderr)
        sys.exit(1)

    # 2. Configure logging
    setup_logger(
        name="newsbot",
        log_level=app_config.log_level,
        log_file="data/newsbot.log",
    )
    logger.info("Initializing Telegram Newspaper Edition Filter Userbot...")

    # 3. Start HTTP Health Check Server immediately (Render requirement)
    await start_http_health_server(port=app_config.port)

    # 4. Load edition rules from editions.json
    try:
        rules = load_editions_config(app_config.editions_config_path)
        logger.info(
            "Loaded %d edition rules from %s (%d active)",
            len(rules),
            app_config.editions_config_path,
            sum(1 for r in rules if r.enabled),
        )
    except Exception as e:
        logger.critical("Failed to load edition rules: %s", e)
        sys.exit(1)

    filter_engine = FilterEngine(rules)

    # 4. Initialize SQLite Database
    db = Database(app_config.database_path)
    try:
        await db.init_db()
        logger.info("Database initialized successfully at %s", app_config.database_path)
    except Exception as e:
        logger.critical("Database initialization failed: %s", e)
        sys.exit(1)

    # 5. Initialize Telethon Client (StringSession if provided, else file session)
    if app_config.tg_session_string:
        logger.info("Using TG_SESSION_STRING from environment (Cloud / Render mode)")
        session = StringSession(app_config.tg_session_string)
    else:
        logger.info("Using local file session at %s", app_config.session_name)
        os.makedirs(os.path.dirname(os.path.abspath(app_config.session_name)), exist_ok=True)
        session = app_config.session_name

    client = TelegramClient(
        session,
        app_config.tg_api_id,
        app_config.tg_api_hash,
    )

    logger.info("Connecting to Telegram...")
    await client.connect()

    if not await client.is_user_authorized():
        if app_config.tg_session_string:
            logger.critical(
                "❌ Fatal: The TG_SESSION_STRING provided in Render is not authorized or has expired. "
                "Please update TG_SESSION_STRING in Render's Environment settings."
            )
            sys.exit(1)
        else:
            logger.info("Session not authorized. Starting interactive login...")
            if app_config.phone_number:
                await client.start(phone=app_config.phone_number)
            else:
                await client.start()

    me = await client.get_me()
    logger.info("Logged in as: %s (@%s, ID: %s)", me.first_name, me.username or "None", me.id)

    # 6. Resolve Monitored Source Channels
    channel_entities = await resolve_channel_entities(client, app_config.all_source_channels)
    if not channel_entities:
        logger.error("No source channels could be resolved! Please verify your .env channel IDs/names.")
        sys.exit(1)

    monitored_ids = list(channel_entities.keys())
    monitored_titles = {
        cid: getattr(ent, "title", str(cid)) for cid, ent in channel_entities.items()
    }
    logger.info("Monitoring %d channels: %s", len(monitored_ids), monitored_titles)

    # Resolve destination entity ('me' = Saved Messages, or a specific channel/chat ID/title)
    destination_entity = None
    dest_str = app_config.destination_chat.strip()

    if dest_str.lower() in ("me", "self", "saved", "saved messages"):
        destination_entity = await client.get_input_entity("me")
        logger.info("Destination configured: Saved Messages ('me')")
    else:
        dest_variants = normalize_target_variants(dest_str)
        # Try direct resolution
        for var in dest_variants:
            try:
                destination_entity = await client.get_input_entity(var)
                logger.info("Destination configured: %s (Resolved via %s)", getattr(destination_entity, 'title', dest_str), var)
                break
            except Exception:
                pass

        # Try dialog scan if direct resolution failed
        if not destination_entity:
            async for dialog in client.iter_dialogs():
                d_id = dialog.id
                d_name_lower = dialog.name.strip().lower()
                for var in dest_variants:
                    if (
                        (isinstance(var, int) and var in (d_id, dialog.entity.id))
                        or (isinstance(var, str) and (var in (str(d_id), str(dialog.entity.id)) or var == d_name_lower))
                    ):
                        try:
                            destination_entity = await client.get_input_entity(dialog.entity)
                            logger.info("Destination configured: '%s' (ID: %s)", dialog.name, dialog.id)
                            break
                        except Exception:
                            pass
                if destination_entity:
                    break

        if not destination_entity:
            logger.warning("Could not resolve destination '%s'. Defaulting to 'Saved Messages' ('me').", dest_str)
            destination_entity = await client.get_input_entity("me")

    delivery_state: Dict[str, object] = {
        "lock": asyncio.Lock(),
        "last_header": None,
        "in_flight": set(),
    }
    checklist_state: Dict[str, object] = {
        "lock": asyncio.Lock(),
        "date": None,
        "message_id": None,
        "delivered_ids": set(),
        "last_text": None,
    }

    # 8. Startup Catch-up Scan (catch any paper uploaded while offline)
    await catch_up_recent_messages(
        client=client,
        channel_entities=channel_entities,
        monitored_titles=monitored_titles,
        filter_engine=filter_engine,
        db=db,
        destination_entity=destination_entity,
        allow_cross_source=app_config.allow_duplicate_across_sources,
        delivery_state=delivery_state,
        checklist_state=checklist_state,
        limit=100,
    )

    # 9. Register Live Message Handler
    @client.on(events.NewMessage(chats=monitored_ids))
    async def handle_new_post(event: events.NewMessage.Event) -> None:
        raw_chat_id, _ = utils.resolve_id(event.chat_id)
        source_title = (
            monitored_titles.get(event.chat_id)
            or monitored_titles.get(raw_chat_id)
            or getattr(event.chat, "title", None)
            or f"Channel ({event.chat_id})"
        )
        await process_and_deliver_message(
            client=client,
            message=event.message,
            chat_id=event.chat_id,
            source_title=source_title,
            filter_engine=filter_engine,
            db=db,
            destination_entity=destination_entity,
            allow_cross_source=app_config.allow_duplicate_across_sources,
            delivery_state=delivery_state,
            checklist_state=checklist_state,
        )

    poller_task = asyncio.create_task(
        poll_channels_periodically(
            client=client,
            channel_entities=channel_entities,
            monitored_titles=monitored_titles,
            filter_engine=filter_engine,
            db=db,
            destination_entity=destination_entity,
            allow_cross_source=app_config.allow_duplicate_across_sources,
            delivery_state=delivery_state,
            checklist_state=checklist_state,
            interval_seconds=120,
            limit=40,
        )
    )

    logger.info("=" * 60)
    logger.info("🟢 Bot is now running and listening for PDF uploads 24/7!")
    logger.info("Matched editions will be sent directly to your destination.")
    logger.info("=" * 60)

    try:
        await client.run_until_disconnected()
    finally:
        poller_task.cancel()
        try:
            await poller_task
        except asyncio.CancelledError:
            pass


def main() -> None:
    """Entry point wrapper."""
    try:
        asyncio.run(run_bot())
    except (KeyboardInterrupt, SystemExit):
        print("\nBot stopped cleanly.")


if __name__ == "__main__":
    main()
