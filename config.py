"""Configuration management and validation for Telegram Newspaper Edition Filter Bot."""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set
from dotenv import load_dotenv

# Load variables from .env file if present
load_dotenv()


@dataclass
class EditionRule:
    """Represents a newspaper edition matching rule."""

    id: str
    name: str
    enabled: bool = True
    match_type: str = "partial"  # "exact", "partial", or "regex"
    patterns: List[str] = field(default_factory=list)
    case_sensitive: bool = False
    include_keywords: List[str] = field(default_factory=list)
    exclude_keywords: List[str] = field(default_factory=list)
    source_groups: List[int] = field(default_factory=list)  # Empty means all groups
    match_caption: bool = True
    priority: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """Convert rule back to dictionary for JSON persistence."""
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "match_type": self.match_type,
            "patterns": self.patterns,
            "case_sensitive": self.case_sensitive,
            "include_keywords": self.include_keywords,
            "exclude_keywords": self.exclude_keywords,
            "source_groups": self.source_groups,
            "match_caption": self.match_caption,
            "priority": self.priority,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EditionRule":
        """Construct and validate an EditionRule instance from dictionary data."""
        name = str(data.get("name", "")).strip()
        if not name:
            raise ValueError("Edition rule missing required 'name' field.")

        rule_id = str(data.get("id") or re.sub(r"[^a-zA-Z0-9_]+", "_", name.lower())).strip("_")
        match_type = str(data.get("match_type", "partial")).lower().strip()
        if match_type not in {"exact", "partial", "regex"}:
            raise ValueError(
                f"Invalid match_type '{match_type}' for edition '{name}'. "
                "Must be one of: 'exact', 'partial', 'regex'."
            )

        patterns = [str(p).strip() for p in data.get("patterns", []) if str(p).strip()]
        if not patterns:
            raise ValueError(f"Edition '{name}' must have at least one non-empty pattern.")

        # Validate regular expressions at load time
        if match_type == "regex":
            flags = 0 if data.get("case_sensitive", False) else re.IGNORECASE
            for pattern in patterns:
                try:
                    re.compile(pattern, flags)
                except re.error as err:
                    raise ValueError(
                        f"Invalid regex pattern '{pattern}' in edition '{name}': {err}"
                    ) from err

        source_groups_raw = data.get("source_groups", [])
        source_groups: List[int] = []
        for sg in source_groups_raw:
            try:
                source_groups.append(int(sg))
            except (ValueError, TypeError) as err:
                raise ValueError(
                    f"Invalid source_group ID '{sg}' in edition '{name}'. Must be an integer."
                ) from err

        return cls(
            id=rule_id,
            name=name,
            enabled=bool(data.get("enabled", True)),
            match_type=match_type,
            patterns=patterns,
            case_sensitive=bool(data.get("case_sensitive", False)),
            include_keywords=[str(k).strip() for k in data.get("include_keywords", []) if str(k).strip()],
            exclude_keywords=[str(k).strip() for k in data.get("exclude_keywords", []) if str(k).strip()],
            source_groups=source_groups,
            match_caption=bool(data.get("match_caption", True)),
            priority=int(data.get("priority", 0)),
        )


@dataclass
class AppConfig:
    """Application configuration validated from environment variables."""

    tg_api_id: int
    tg_api_hash: str
    source_channel_1: str
    source_channel_2: str
    destination_chat: str = "me"
    phone_number: Optional[str] = None
    tg_session_string: Optional[str] = None
    port: int = 8080
    additional_source_channels: List[str] = field(default_factory=list)
    session_name: str = "data/newsbot_user"
    log_level: str = "INFO"
    database_path: Path = Path("data/newsbot.db")
    editions_config_path: Path = Path("config/editions.json")
    allow_duplicate_across_sources: bool = False

    @property
    def all_source_channels(self) -> List[str]:
        """Return combined list of all target source channel names or IDs."""
        channels = [self.source_channel_1, self.source_channel_2]
        channels.extend(self.additional_source_channels)
        return [c.strip() for c in channels if c.strip()]

    def __repr__(self) -> str:
        """Mask api_hash in string representation for security."""
        masked_hash = f"{self.tg_api_hash[:4]}...{self.tg_api_hash[-4:]}" if len(self.tg_api_hash) > 8 else "***"
        return (
            f"AppConfig(tg_api_id={self.tg_api_id}, tg_api_hash='{masked_hash}', "
            f"source_channel_1='{self.source_channel_1}', source_channel_2='{self.source_channel_2}', "
            f"destination_chat='{self.destination_chat}', session_name='{self.session_name}', "
            f"log_level='{self.log_level}')"
        )


def load_config() -> AppConfig:
    """Load and validate all application configuration settings."""
    api_id_raw = os.getenv("TG_API_ID", "").strip()
    if not api_id_raw:
        raise ValueError("Missing required environment variable: TG_API_ID (get it from https://my.telegram.org)")
    try:
        tg_api_id = int(api_id_raw)
    except ValueError as err:
        raise ValueError(f"TG_API_ID must be a valid integer, got '{api_id_raw}'") from err

    tg_api_hash = os.getenv("TG_API_HASH", "").strip()
    if not tg_api_hash:
        raise ValueError("Missing required environment variable: TG_API_HASH (get it from https://my.telegram.org)")

    source_channel_1 = (os.getenv("SOURCE_CHANNEL_1") or os.getenv("SOURCE_GROUP_1_ID") or "").strip()
    source_channel_2 = (os.getenv("SOURCE_CHANNEL_2") or os.getenv("SOURCE_GROUP_2_ID") or "").strip()
    if not source_channel_1 and not source_channel_2:
        raise ValueError("Please provide at least one source channel (SOURCE_CHANNEL_1) in your environment variables.")

    destination_chat = (os.getenv("DESTINATION_CHAT") or os.getenv("DESTINATION_CHAT_ID") or "me").strip()
    phone_number = os.getenv("PHONE_NUMBER", "").strip() or None
    tg_session_string = os.getenv("TG_SESSION_STRING", "").strip() or None

    port_raw = os.getenv("PORT", "8080").strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 8080

    additional_raw = (os.getenv("ADDITIONAL_SOURCE_CHANNELS") or os.getenv("ADDITIONAL_SOURCE_GROUP_IDS") or "").strip()
    additional_channels = [item.strip() for item in additional_raw.split(",") if item.strip()]

    session_name = os.getenv("SESSION_NAME", "data/newsbot_user").strip()
    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    database_path = Path(os.getenv("DATABASE_PATH", "data/newsbot.db"))
    editions_config_path = Path(os.getenv("EDITIONS_CONFIG_PATH", "config/editions.json"))
    allow_duplicate_raw = os.getenv("ALLOW_DUPLICATE_ACROSS_SOURCES", "false").strip().lower()
    allow_duplicate_across_sources = allow_duplicate_raw in {"true", "1", "yes"}

    return AppConfig(
        tg_api_id=tg_api_id,
        tg_api_hash=tg_api_hash,
        source_channel_1=source_channel_1,
        source_channel_2=source_channel_2,
        destination_chat=destination_chat,
        phone_number=phone_number,
        tg_session_string=tg_session_string,
        port=port,
        additional_source_channels=additional_channels,
        session_name=session_name,
        log_level=log_level,
        database_path=database_path,
        editions_config_path=editions_config_path,
        allow_duplicate_across_sources=allow_duplicate_across_sources,
    )


def load_editions_config(config_path: Path) -> List[EditionRule]:
    """Load and parse edition rules from JSON file."""
    if not config_path.exists():
        raise FileNotFoundError(f"Editions configuration file not found at: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        try:
            raw_data = json.load(f)
        except json.JSONDecodeError as err:
            raise ValueError(f"Failed to parse JSON in {config_path}: {err}") from err

    raw_editions = raw_data.get("editions", [])
    if not isinstance(raw_editions, list):
        raise ValueError(f"Root field 'editions' in {config_path} must be a list.")

    rules: List[EditionRule] = []
    for idx, item in enumerate(raw_editions):
        if not isinstance(item, dict):
            raise ValueError(f"Edition entry at index {idx} must be a JSON object.")
        rules.append(EditionRule.from_dict(item))

    return rules


def save_editions_config(config_path: Path, rules: List[EditionRule]) -> None:
    """Save edition rules to JSON file, preserving formatting."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "_comment": "Configure newspaper edition patterns below. Filenames and captions will be evaluated against these rules.",
        "editions": [rule.to_dict() for rule in rules],
    }
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
