"""Generate Telethon StringSession for cloud hosting (Render, Railway, VPS).

Run this script once locally on your machine:
    python generate_session.py

It connects to Telegram, prompts for your login code, and displays your
TG_SESSION_STRING so you can paste it into Render's Environment Variables.
"""

import asyncio
import os
import sys
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.sessions import StringSession

load_dotenv()


async def main() -> None:
    api_id_raw = os.getenv("TG_API_ID", "").strip()
    api_hash = os.getenv("TG_API_HASH", "").strip()
    phone = os.getenv("PHONE_NUMBER", "").strip() or None

    if not api_id_raw or not api_hash:
        print("❌ Error: TG_API_ID and TG_API_HASH must be configured in your .env file.")
        print("Get them from https://my.telegram.org")
        sys.exit(1)

    try:
        api_id = int(api_id_raw)
    except ValueError:
        print(f"❌ Error: TG_API_ID must be a number, got '{api_id_raw}'")
        sys.exit(1)

    print("Connecting to Telegram to generate your StringSession...")
    client = TelegramClient(StringSession(), api_id, api_hash)

    if phone:
        await client.start(phone=phone)
    else:
        await client.start()

    session_str = client.session.save()
    me = await client.get_me()

    print("\n" + "=" * 70)
    print("✅ SUCCESS! Logged in as:", me.first_name, f"(@{me.username or 'NoUsername'})")
    print("=" * 70)
    print("\nHere is your TG_SESSION_STRING (copy everything between the lines):\n")
    print("-" * 70)
    print(session_str)
    print("-" * 70)
    print("\n👉 On Render (or cloud hosting):")
    print("Add this environment variable in Render's 'Environment' dashboard:")
    print("Key:   TG_SESSION_STRING")
    print(f"Value: {session_str}")
    print("\nThis allows the bot to stay logged in permanently on Render without asking for codes!")

    # Optionally append to .env
    env_path = ".env"
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            content = f.read()
        if "TG_SESSION_STRING=" not in content:
            with open(env_path, "a", encoding="utf-8") as f:
                f.write(f"\nTG_SESSION_STRING={session_str}\n")
            print("\n(Also automatically saved to your local .env file!)")

    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
