"""Helper utility to display all Telegram channels/groups your account has joined.

Run this script once to see the exact names and IDs of your private channels:
    python list_channels.py
"""

import asyncio
import os
import sys
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.tl.types import Channel, Chat

load_dotenv()


async def main() -> None:
    api_id_raw = os.getenv("TG_API_ID", "").strip()
    api_hash = os.getenv("TG_API_HASH", "").strip()
    phone = os.getenv("PHONE_NUMBER", "").strip() or None
    session_name = os.getenv("SESSION_NAME", "data/newsbot_user")

    if not api_id_raw or not api_hash:
        print("❌ Error: TG_API_ID and TG_API_HASH must be configured in your .env file.")
        print("Get them for free from https://my.telegram.org")
        sys.exit(1)

    try:
        api_id = int(api_id_raw)
    except ValueError:
        print(f"❌ Error: TG_API_ID must be a number, got '{api_id_raw}'")
        sys.exit(1)

    os.makedirs(os.path.dirname(os.path.abspath(session_name)), exist_ok=True)
    client = TelegramClient(session_name, api_id, api_hash)

    print("Connecting to Telegram...")
    if phone:
        await client.start(phone=phone)
    else:
        await client.start()

    me = await client.get_me()
    print(f"\n✅ Logged in successfully as: {me.first_name} (@{me.username or 'NoUsername'}, ID: {me.id})")
    print("\n" + "=" * 70)
    print(" CHANNELS & GROUPS YOUR ACCOUNT HAS JOINED")
    print("=" * 70)

    count = 0
    async for dialog in client.iter_dialogs():
        entity = dialog.entity
        if isinstance(entity, (Channel, Chat)):
            count += 1
            chat_type = "Channel" if getattr(entity, "broadcast", False) else "Group"
            is_private = "Private" if not getattr(entity, "username", None) else f"@{entity.username}"
            print(f"[{count:02d}] {dialog.name}")
            print(f"     ID: {dialog.id}")
            print(f"     Type: {chat_type} ({is_private})")
            print("-" * 70)

    print(f"\nFound {count} channels/groups.")
    print("\nCopy the ID or Name of your 2 newspaper channels into your .env file:")
    print("SOURCE_CHANNEL_1=<channel_id_or_name>")
    print("SOURCE_CHANNEL_2=<channel_id_or_name>")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
