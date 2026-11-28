# Telegram Newspaper Edition Filter Bot

A production-ready, lightweight, asynchronous Telegram bot built with Python 3.11+ and the Telegram Bot API. It monitors two (or more) Telegram source groups 24/7, detects newly posted newspaper PDF editions, matches filenames and captions against user-configurable rules in `editions.json`, and automatically forwards only the matching editions directly to your personal Telegram chat or channel without downloading or re-uploading files.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Key Features](#2-key-features)
3. [Architecture & Workflow](#3-architecture--workflow)
4. [Prerequisites](#4-prerequisites)
5. [Telegram Setup Guide](#5-telegram-setup-guide)
   - [5.1 Creating the Bot via @BotFather](#51-creating-the-bot-via-botfather)
   - [5.2 Group Privacy Mode & Admin Rights](#52-group-privacy-mode--admin-rights)
   - [5.3 Obtaining Telegram Chat & Group IDs](#53-obtaining-telegram-chat--group-ids)
   - [5.4 Setting Up the Destination Chat](#54-setting-up-the-destination-chat)
6. [Edition Filtering Engine Configuration](#6-edition-filtering-engine-configuration)
   - [6.1 Pattern Matching Modes](#61-pattern-matching-modes)
   - [6.2 Rule Schema](#62-rule-schema)
   - [6.3 Practical Configuration Examples](#63-practical-configuration-examples)
7. [Local Installation & Setup](#7-local-installation--setup)
8. [Bot Commands & Administration](#8-bot-commands--administration)
9. [Automated Testing](#9-automated-testing)
10. [24/7 Cloud Deployment Guide](#10-247-cloud-deployment-guide)
    - [10.1 Oracle Cloud Always Free VM (Recommended)](#101-oracle-cloud-always-free-vm-recommended)
    - [10.2 systemd Service for 24/7 Auto-Start & Crash Recovery](#102-systemd-service-for-247-auto-start--crash-recovery)
    - [10.3 Render Free Tier Analysis & Limitations](#103-render-free-tier-analysis--limitations)
11. [Troubleshooting & FAQ](#11-troubleshooting--faq)
12. [Security & Best Practices](#12-security--best-practices)
13. [Future Extensibility](#13-future-extensibility)

---

## 1. Project Overview

In many newspaper distribution channels, multiple editions (morning, evening, regional, supplements, state-specific variants) are uploaded simultaneously as PDF documents into large Telegram groups. Finding and manually downloading only your required editions every morning is tedious.

This bot automates the entire ingestion pipeline:
- Listens to multiple source groups concurrently.
- Filters out non-PDF files, images, voice notes, stickers, and conversational chatter.
- Evaluates PDF filenames and captions against customizable rules.
- Utilizes Telegram's server-side `copyMessage` API to transfer the file to your personal chat instantly with zero local disk download overhead and zero bandwidth waste.
- Prevents duplicate deliveries using a high-performance local SQLite database with Write-Ahead Logging (WAL).
- Runs 24/7 on free cloud hosting (e.g., Oracle Cloud Always Free VM).

---

## 2. Key Features

- **Asynchronous & Non-Blocking**: Built with `python-telegram-bot` (v21+) using `asyncio`.
- **Zero-Bandwidth Forwarding**: Leverages Telegram's server-side `copyMessage` endpoint. Files are copied directly on Telegram's cloud servers. The bot server requires negligible network traffic and minimal RAM (~30-50 MB).
- **Flexible Pattern Matching Engine**:
  - Exact filename matching (with or without `.pdf` extension).
  - Case-insensitive substring matching.
  - Regular expressions (POSIX/Python regex syntax with pre-compilation).
  - Include keywords (all must be present) and exclude keywords (disqualifies file if any present).
  - Fallback matching on message captions when filenames are generic (e.g., `doc_01.pdf`).
  - Source-group-specific constraints and rule priority levels.
- **Persistent SQLite Deduplication**: Tracks unique file IDs (`file_unique_id`) and message coordinates (`source_chat_id`, `source_message_id`) across restarts to prevent duplicate deliveries.
- **Security-First Architecture**:
  - Automatic log redaction: Bot API tokens matching `\d+:[A-Za-z0-9_-]{35}` are masked in all console and file logs.
  - Role-based authorization: Administrative commands (`/status`, `/test`, `/recent`, `/toggle`) are restricted to the bot owner (`OWNER_TELEGRAM_ID`).
- **Interactive Control**: Toggle edition rules on/off directly from Telegram using `/toggle <edition_id>` without editing configuration files or restarting the bot.

---

## 3. Architecture & Workflow

```
[ Telegram Source Group 1 ] ──┐
                              ├─► (Telegram Bot API Updates)
[ Telegram Source Group 2 ] ──┘                │
                                               ▼
                                      [ handlers.py ]
                                               │
                                 ┌─────────────┴─────────────┐
                                 ▼                           ▼
                        Non-PDF / Non-Source?       Valid Source PDF
                             [ Ignored ]                     │
                                                             ▼
                                                    [ filters.py ]
                                                (Evaluates filename/caption
                                                 against editions.json)
                                                             │
                                                     ┌───────┴───────┐
                                                     ▼               ▼
                                                 No Match        Rule Matched
                                                [ Ignored ]          │
                                                                     ▼
                                                             [ database.py ]
                                                        (Duplicate check via WAL SQLite)
                                                                     │
                                                             ┌───────┴───────┐
                                                             ▼               ▼
                                                         Duplicate        New File
                                                        [ Ignored ]          │
                                                                             ▼
                                                                  [ telegram_service.py ]
                                                                 (copyMessage + clean caption)
                                                                             │
                                                                             ▼
                                                                [ Your Personal Chat ]
```

### Modular Structure

```
newspaper-filter-bot/
├── bot.py                  # Application entry point, setup, and polling loop
├── config.py               # Environment validation & JSON edition rules loader
├── filters.py              # Pure filtering engine (regex, partial, exact, keywords)
├── database.py             # SQLite persistence, duplicate detection, and analytics
├── handlers.py             # Telegram command & document message handlers
├── telegram_service.py     # Server-side copyMessage, retries, and rate limit handling
├── logger.py               # Structured logging with automatic token redaction
│
├── config/
│   └── editions.json       # Configurable edition rules (editable without code changes)
├── data/
│   ├── .gitkeep            # Data directory placeholder (DB & logs saved here)
│   └── newsbot.db          # Auto-generated SQLite database (git-ignored)
│
├── tests/
│   ├── test_filters.py     # Tests for filtering engine, regex, normalization, keywords
│   ├── test_database.py    # Tests for SQLite deduplication, cross-source, and persistence
│   └── test_handlers.py    # Tests for Telegram handlers, authorization, and retries
│
├── requirements.txt        # Python package dependencies
├── pytest.ini              # Pytest configuration
├── .env.example            # Environment variable template
├── .gitignore              # Files excluded from git tracking
└── README.md               # Complete operational and deployment documentation
```

---

## 4. Prerequisites

- Python 3.11 or higher
- A Telegram account
- A bot token from [@BotFather](https://t.me/BotFather)
- Linux VPS (Ubuntu 22.04 LTS / 24.04 LTS recommended) or local computer

---

## 5. Telegram Setup Guide

### 5.1 Creating the Bot via @BotFather

1. Open Telegram and search for [@BotFather](https://t.me/BotFather).
2. Send `/newbot`.
3. Choose a display name (e.g., `Newspaper Edition Filter`).
4. Choose a unique username ending with `bot` (e.g., `MyNewsFilterBot`).
5. BotFather will provide an HTTP API token formatted like:
   `7123456789:AAFlkjhsdf89234jh-sdf89234hkjsdf9`
   **Save this token. Keep it private.**

### 5.2 Group Privacy Mode & Admin Rights

> [!IMPORTANT]
> By default, Telegram bots operate in **Privacy Mode**. In Privacy Mode, a bot inside a group only receives messages that start with a slash command (`/`), reply to the bot, or mention the bot by username. It will **NOT** see general document uploads.

You have two solutions (choose one):

#### Solution A: Disable Privacy Mode (Recommended)
1. In [@BotFather](https://t.me/BotFather), send `/setprivacy`.
2. Select your bot.
3. Select **Disable**.
4. BotFather will confirm: `Privacy mode is now disabled for [YourBot]`.
5. Now, the bot will receive all document messages posted to groups it is a member of, even as a regular member.

#### Solution B: Grant Administrator Privileges
If the group owner does not allow regular bots to read messages, promote your bot to an **Administrator** in both source groups with at least the permission **"Read Messages"** (or "Manage Messages").

> [!NOTE]
> Telegram bots cannot access messages posted before the bot joined the group. Only new messages sent after the bot joins will be received.

### 5.3 Obtaining Telegram Chat & Group IDs

You need the integer IDs for:
- Source Group 1
- Source Group 2
- Your personal user ID (or destination channel ID)

#### Method 1: Using @userinfobot or @raw_data_bot
1. Open [@userinfobot](https://t.me/userinfobot) and tap `/start`. It will reply with your personal **Id** (e.g., `987654321`). This is your `OWNER_TELEGRAM_ID` and `DESTINATION_CHAT_ID`.
2. To find group IDs: Add [@raw_data_bot](https://t.me/raw_data_bot) temporarily to the group. It will post a JSON message containing `"chat": {"id": -1001234567890, ...}`. Copy the ID (including the negative sign `-100...`) and remove the bot from the group.

#### Method 2: Using Telegram Web (WebZ / WebA)
1. Open [web.telegram.org](https://web.telegram.org) in a browser.
2. Click on the source group.
3. Look at the URL in your browser address bar:
   `https://web.telegram.org/a/#-1001987654321`
   The portion `-1001987654321` is the exact Group ID.

### 5.4 Setting Up the Destination Chat

- **Option A: Personal Chat (Default)**: Set `DESTINATION_CHAT_ID` to your personal User ID.
  > **Crucial**: You **must** open your bot's chat in Telegram and press `/start` at least once. Telegram bots cannot initiate messages to users who haven't started them first.
- **Option B: Private Channel**: Create a private Telegram channel (e.g., "My Daily Newspapers"), add your bot as an Administrator with "Post Messages" permission, and set `DESTINATION_CHAT_ID` to the channel ID (e.g., `-100xxxxxxxxxx`).

---

## 6. Edition Filtering Engine Configuration

Edition rules are stored in `config/editions.json`. You can modify this file anytime without touching Python code.

### 6.1 Pattern Matching Modes

| Mode | Key (`match_type`) | Description | Example |
| :--- | :--- | :--- | :--- |
| **Exact** | `"exact"` | Matches the full filename (with or without `.pdf`). | Matches `City_Times.pdf`, does not match `Sub_City_Times.pdf` |
| **Partial** | `"partial"` | Case-insensitive substring search anywhere in filename or caption. | `"MUMBAI"` matches `Daily_MUMBAI_Morning.pdf` |
| **Regex** | `"regex"` | Regular expression for sophisticated matching (e.g. date patterns). | `^CHRONICLE_(DELHI\|MUMBAI)_\d{8}\.pdf$` |

### 6.2 Rule Schema

```json
{
  "id": "unique_rule_identifier",
  "name": "Human-Readable Display Name",
  "enabled": true,
  "match_type": "partial",
  "patterns": [
    "PATTERN_1",
    "PATTERN_2"
  ],
  "case_sensitive": false,
  "include_keywords": ["Keyword_Must_Exist"],
  "exclude_keywords": ["Do_Not_Want_This"],
  "match_caption": true,
  "source_groups": [],
  "priority": 10
}
```

- `id` *(string)*: Unique identifier used by `/toggle <id>`.
- `name` *(string)*: Display name shown in notification captions.
- `enabled` *(boolean)*: `true` to actively process; `false` to ignore.
- `match_type` *(string)*: `"exact"`, `"partial"`, or `"regex"`.
- `patterns` *(list of strings)*: One or more target patterns.
- `case_sensitive` *(boolean)*: `false` (default) ignores upper/lowercase differences.
- `include_keywords` *(list)*: If specified, **all** keywords in this list must be present in the filename/caption.
- `exclude_keywords` *(list)*: If **any** keyword in this list appears, the file is rejected immediately.
- `match_caption` *(boolean)*: If `true`, checks the message caption when filename alone doesn't match.
- `source_groups` *(list of integers)*: Restricts rule to specific groups (e.g. `[-1001234567890]`). Leave empty `[]` to monitor across all configured groups.
- `priority` *(integer)*: Higher numbers take precedence if a document matches multiple rules.

### 6.3 Practical Configuration Examples

Edit `config/editions.json`:

```json
{
  "_comment": "Configure newspaper edition patterns below.",
  "editions": [
    {
      "id": "hindustan_delhi",
      "name": "Hindustan Times - Delhi City Edition",
      "enabled": true,
      "match_type": "partial",
      "patterns": [
        "HT_DELHI",
        "Hindustan-Times-Delhi"
      ],
      "include_keywords": ["Final"],
      "exclude_keywords": ["Supplement", "Weekly"],
      "match_caption": true,
      "source_groups": [],
      "priority": 10
    },
    {
      "id": "financial_express_regex",
      "name": "Financial Express - Main",
      "enabled": true,
      "match_type": "regex",
      "patterns": [
        "^FE_(DELHI|MUMBAI)_\\d{4}-\\d{2}-\\d{2}\\.pdf$"
      ],
      "include_keywords": [],
      "exclude_keywords": [],
      "match_caption": false,
      "source_groups": [],
      "priority": 5
    }
  ]
}
```

---

## 7. Local Installation & Setup

### Step 1: Clone or Navigate to Project
```bash
cd /path/to/newspaper-filter-bot
```

### Step 2: Create a Virtual Environment
```bash
python3 -m venv .venv
# On Linux / macOS:
source .venv/bin/activate
# On Windows PowerShell:
.\.venv\Scripts\Activate.ps1
```

### Step 3: Install Dependencies
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### Step 4: Configure Environment Variables
Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```
Open `.env` in any text editor and fill in your values:
```env
BOT_TOKEN=7123456789:AAFlkjhsdf89234jh-sdf89234hkjsdf9
OWNER_TELEGRAM_ID=123456789
SOURCE_GROUP_1_ID=-1001111111111
SOURCE_GROUP_2_ID=-1002222222222
DESTINATION_CHAT_ID=123456789
LOG_LEVEL=INFO
ALLOW_DUPLICATE_ACROSS_SOURCES=false
```

### Step 5: Run the Bot
```bash
python bot.py
```
You should see:
```text
2026-11-18 18:00:00 | INFO     | newsbot:main:39 - Initializing Telegram Newspaper Edition Filter Bot...
2026-11-18 18:00:00 | INFO     | newsbot:main:50 - Loaded 4 edition rules from config/editions.json (3 enabled)
2026-11-18 18:00:00 | INFO     | newsbot:main:61 - Database initialized successfully at data/newsbot.db
2026-11-18 18:00:00 | INFO     | newsbot:main:84 - Bot started successfully. Listening for document updates in source groups...
```

---

## 8. Bot Commands & Administration

Send commands to the bot directly from your personal chat:

| Command | Permission | Description |
| :--- | :--- | :--- |
| `/start` | Public | Welcome message and summary of the bot's purpose. |
| `/help` | Public | Comprehensive command list and operational instructions. |
| `/edition` or `/editions` | Public | List all configured editions, matching modes, and ON/OFF status. |
| `/groups` | Public | Display configured source groups and destination chat ID. |
| `/status` | **Owner Only** | System status, active rules count, today's deliveries, total delivered, total failed. |
| `/recent` | **Owner Only** | Shows the last 10 delivered editions with file names and timestamps. |
| `/test` | **Owner Only** | Tests bot access to destination chat and verifies source group connectivity. |
| `/toggle <id>` | **Owner Only** | Interactively enables or disables an edition rule and saves changes to `editions.json`. |

---

## 9. Automated Testing

The project includes automated tests covering all requirements:
- Exact, case-sensitive, case-insensitive, and partial matching
- Regular expression parsing and evaluation
- Inclusion and exclusion keyword filters
- Similar edition name collision prevention
- Non-PDF file filtering and generic filename fallback to captions
- Source group-specific rule isolation
- SQLite duplicate detection, cross-source delivery policies, and restart persistence
- Telegram rate limiting (`RetryAfter`) and temporary failure recovery
- Administrative authorization guards

To execute the test suite:
```bash
pytest -v
```

---

## 10. 24/7 Cloud Deployment Guide

### 10.1 Oracle Cloud Always Free VM (Recommended)

Oracle Cloud Infrastructure (OCI) offers an **Always Free** tier that provides a free compute VM (Ampere A1 ARM with up to 4 OCPUs / 24 GB RAM, or AMD E2.1.Micro x86) running Ubuntu Linux. This is ideal for running this bot 24/7 at **$0/month**.

#### Step 1: Launch Ubuntu Instance
1. Sign up / Log in to [Oracle Cloud Console](https://cloud.oracle.com).
2. Go to **Compute** > **Instances** > **Create Instance**.
3. Name: `newsbot-vm`.
4. Image: **Ubuntu 22.04 LTS** or **Ubuntu 24.04 LTS**.
5. Shape: **VM.Standard.E2.1.Micro** (Always Free Eligible) or **VM.Standard.A1.Flex**.
6. Download the private SSH key (`id_rsa`).
7. Click **Create** and copy the Public IP address once provisioned.

#### Step 2: Connect via SSH
```bash
ssh -i /path/to/id_rsa ubuntu@YOUR_VM_PUBLIC_IP
```

#### Step 3: Install Python 3.11+ and Git
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-pip python3-venv git
```

#### Step 4: Clone the Project
```bash
git clone https://github.com/your-username/newsbot.git /home/ubuntu/newsbot
cd /home/ubuntu/newsbot
```
*(Or upload your project files using `scp` or `rsync`)*.

#### Step 5: Set Up Virtual Environment & Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

#### Step 6: Configure Environment
```bash
cp .env.example .env
nano .env
```
Fill in your production `BOT_TOKEN`, `OWNER_TELEGRAM_ID`, `SOURCE_GROUP_1_ID`, `SOURCE_GROUP_2_ID`, and `DESTINATION_CHAT_ID`. Press `Ctrl+O` then `Enter` to save, and `Ctrl+X` to exit.

---

### 10.2 systemd Service for 24/7 Auto-Start & Crash Recovery

To ensure the bot starts automatically on server boot, runs continuously in the background, and restarts automatically if it ever crashes, configure a systemd service:

#### Step 1: Create Service Unit File
```bash
sudo nano /etc/systemd/system/newsbot.service
```

Paste the following configuration:
```ini
[Unit]
Description=Telegram Newspaper Edition Filter Bot
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/newsbot
ExecStart=/home/ubuntu/newsbot/.venv/bin/python /home/ubuntu/newsbot/bot.py
Restart=always
RestartSec=10
EnvironmentFile=/home/ubuntu/newsbot/.env

# Security sandbox flags
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=read-only
ReadWritePaths=/home/ubuntu/newsbot/data /home/ubuntu/newsbot/config

[Install]
WantedBy=multi-user.target
```

#### Step 2: Enable & Start the Service
```bash
sudo systemctl daemon-reload
sudo systemctl enable newsbot.service
sudo systemctl start newsbot.service
```

#### Step 3: Check Service Status & Logs
Check if the bot is running:
```bash
sudo systemctl status newsbot.service
```

View live logs:
```bash
sudo journalctl -u newsbot.service -f
```

#### Step 4: Updating the Bot in the Future
```bash
cd /home/ubuntu/newsbot
git pull
source .venv/bin/activate
pip install -r requirements.txt
sudo systemctl restart newsbot.service
```

---

### 10.3 Render Free Tier Analysis & Limitations

Can you run this bot on Render's free tier?

| Metric | Render Free Web Service | Oracle Cloud VM |
| :--- | :--- | :--- |
| **Price** | $0/month | $0/month |
| **Continuous 24/7** | ❌ **No** (Sleeps after 15 min of HTTP inactivity) | ✅ **Yes** (Runs 24/7 true VPS) |
| **Process Type** | Web Service (requires open HTTP port) | Background systemd daemon |
| **Background Workers** | ❌ Paid only ($7+/mo) | ✅ Free |
| **Disk Persistence** | ❌ Ephemeral (SQLite resets on spin-down) | ✅ Persistent block storage |

**Why Render Free Web Service is unsuitable for long-polling bots:**
1. **Sleep / Spin-down**: Render's free tier spins down web services if they do not receive incoming HTTP requests for 15 minutes. Long-polling Telegram bots do not receive incoming HTTP requests (they maintain outbound connections to Telegram), meaning Render will put the container to sleep after 15 minutes.
2. **Ephemeral Disk**: SQLite files on free instances are wiped whenever the container restarts or re-deploys, erasing deduplication records.
3. **Background Worker Requirement**: Render requires a paid plan ($7/mo) for dedicated background workers.

**Conclusion**: Use the **Oracle Cloud Always Free VM** for reliable 24/7 polling and persistent SQLite storage.

---

## 11. Troubleshooting & FAQ

### Issue: Bot is in the source group but does not forward documents
1. **Check Privacy Mode**: In [@BotFather](https://t.me/BotFather), run `/setprivacy` > Select your bot > Set to **Disable**. If you do not disable privacy mode, the bot cannot see document uploads unless it is made an Administrator.
2. **Old Messages**: Bots cannot read messages sent prior to being added. Upload a fresh test PDF to test.
3. **Check Group ID**: Run `/test` from your owner chat to check if the bot can reach the configured source group IDs.

### Issue: `Inaccessible chat` or `Chat not found`
- For private user chats (`DESTINATION_CHAT_ID`), the user **must** open the bot in Telegram and press `/start`. Telegram prohibits bots from messaging users who haven't started them.
- Ensure Group IDs for supergroups start with `-100`.

### Issue: "Forbidden: bot was kicked from the supergroup chat"
- The bot was removed from the source group. Re-add the bot and verify its permissions.

### Issue: A file was uploaded but not forwarded
- Check if the file is an actual PDF (`.pdf` extension or `application/pdf` MIME type). Non-PDFs are discarded by design.
- Check `config/editions.json` rules: ensure the target pattern matches and no `exclude_keywords` are present in the filename or caption.
- Check if the file was already delivered earlier (duplicates are skipped).

---

## 12. Security & Best Practices

- **Never Commit Secrets**: The `.env` file and SQLite database are included in `.gitignore`.
- **Token Masking**: All application logging passes through `TokenRedactionFilter` in `logger.py`, ensuring Telegram bot tokens are redacted as `[REDACTED_TOKEN]` before hitting terminal or disk logs.
- **Owner Authentication**: Any command that alters bot state or displays sensitive configuration is decorated with `@owner_only`.
- **Database Durability**: SQLite operates with `PRAGMA journal_mode=WAL;` and `PRAGMA synchronous=NORMAL;`, providing ACID safety without disk write bottlenecks.

---

## 13. Future Extensibility

The codebase is built cleanly with dependency injection and modular interfaces to support future enhancements without major refactoring:

1. **Multiple Destination Chats**: Expand `destination_chat_id` in `config.py` to a mapping of `edition_id -> List[destination_chat_ids]`.
2. **Scheduled Delivery**: Add an ingestion queue table in SQLite and a background `apscheduler` / Telegram JobQueue task to aggregate and deliver PDFs in a single morning digest (e.g., at 07:00 AM).
3. **Cloud Storage Backup**: Add an asynchronous upload hook in `telegram_service.py` to push matched PDFs to Amazon S3, Google Cloud Storage, or Nextcloud.
4. **Web Admin UI**: Expose a lightweight FastAPI or Flask dashboard on top of `database.py` and `config.py` for graphical rule management.

