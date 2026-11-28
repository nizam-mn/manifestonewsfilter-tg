"""Telegram API communication service handling reliable server-side PDF copying and retries."""

import asyncio
import logging
from typing import Optional, Tuple
from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import NetworkError, RetryAfter, TelegramError, TimedOut

logger = logging.getLogger("newsbot")


def format_delivery_caption(
    edition_name: str,
    source_label: str,
    filename: Optional[str],
) -> str:
    """Format clean notification caption attached directly to the copied PDF document."""
    file_display = filename if filename else "Document.pdf"
    return (
        "📰 <b>Newspaper Edition Received</b>\n\n"
        f"<b>Edition:</b> {edition_name}\n"
        f"<b>Source:</b> {source_label}\n"
        f"<b>File:</b> {file_display}"
    )


class TelegramDeliveryService:
    """Handles delivery of PDF documents using server-side copyMessage with robust retry logic."""

    def __init__(self, bot: Bot, max_retries: int = 3) -> None:
        self.bot = bot
        self.max_retries = max_retries

    async def copy_pdf(
        self,
        source_chat_id: int,
        source_message_id: int,
        destination_chat_id: int,
        file_id: str,
        edition_name: str,
        source_label: str,
        filename: Optional[str],
    ) -> Tuple[bool, Optional[int], Optional[str]]:
        """
        Deliver PDF to destination chat via server-side copyMessage or send_document.

        Returns:
            Tuple[bool, Optional[int], Optional[str]]:
                (success, delivered_message_id, error_message)
        """
        caption = format_delivery_caption(
            edition_name=edition_name,
            source_label=source_label,
            filename=filename,
        )

        # Retry loop with exponential backoff
        for attempt in range(1, self.max_retries + 1):
            try:
                # Primary method: server-side copy_message (copies without download/re-upload)
                copied_msg = await self.bot.copy_message(
                    chat_id=destination_chat_id,
                    from_chat_id=source_chat_id,
                    message_id=source_message_id,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                )
                logger.info(
                    "Successfully delivered edition '%s' (file: %s) to chat %s (msg_id: %s)",
                    edition_name,
                    filename,
                    destination_chat_id,
                    copied_msg.message_id,
                )
                return True, copied_msg.message_id, None

            except RetryAfter as e:
                if hasattr(e.retry_after, "total_seconds"):
                    retry_wait = int(e.retry_after.total_seconds()) + 1
                else:
                    retry_wait = int(e.retry_after) + 1
                logger.warning(
                    "Telegram rate limit hit. Waiting %s seconds before retry (attempt %s/%s)...",
                    retry_wait,
                    attempt,
                    self.max_retries,
                )
                if attempt == self.max_retries:
                    return False, None, f"Rate limited: retry_after {e.retry_after}s exceeded"
                await asyncio.sleep(retry_wait)

            except (TimedOut, NetworkError) as e:
                wait_time = 2**attempt
                logger.warning(
                    "Temporary network error on attempt %s/%s: %s. Retrying in %ss...",
                    attempt,
                    self.max_retries,
                    e,
                    wait_time,
                )
                if attempt == self.max_retries:
                    return False, None, f"Network timeout/error after {self.max_retries} attempts: {e}"
                await asyncio.sleep(wait_time)

            except TelegramError as e:
                # If copy_message fails (for example if content is protected), fallback to send_document by file_id
                logger.warning(
                    "copy_message failed: %s. Attempting fallback via send_document with file_id...",
                    e,
                )
                try:
                    sent_msg = await self.bot.send_document(
                        chat_id=destination_chat_id,
                        document=file_id,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                    )
                    logger.info(
                        "Fallback send_document succeeded for edition '%s' to chat %s",
                        edition_name,
                        destination_chat_id,
                    )
                    return True, sent_msg.message_id, None
                except Exception as fallback_err:
                    err_msg = f"Delivery failed: copy_message error ({e}), send_document error ({fallback_err})"
                    logger.error(err_msg)
                    return False, None, err_msg

            except Exception as e:
                err_msg = f"Unexpected delivery error: {e}"
                logger.error(err_msg, exc_info=True)
                return False, None, err_msg

        return False, None, "Exceeded maximum retry attempts"

    async def verify_chat_access(self, chat_id: int) -> Tuple[bool, str]:
        """Verify whether the bot can access and send messages to the given chat ID."""
        try:
            chat = await self.bot.get_chat(chat_id=chat_id)
            title = chat.title or chat.username or chat.first_name or str(chat_id)
            return True, f"Accessible: {title} (Type: {chat.type})"
        except TelegramError as e:
            return False, f"Inaccessible chat {chat_id}: {e}"
