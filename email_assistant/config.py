"""Configuration loading for the app-only Exchange assistant."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class AppOnlyMailboxConfig:
    """Connection details for one app-only mailbox context."""
    tenant_id: str
    client_id: str
    service_principal_object_id: str
    cert_path: Path
    key_path: Path
    cert_thumbprint: str
    mailbox_user_id: str
    from_address: str | None = None
    scope_name: str | None = None
    scope_tag: str | None = None


@dataclass(frozen=True)
class Settings:
    allow_send: bool
    lookback_minutes: int
    top_n: int
    reply_tone: str
    reply_detail_level: str
    preference_profile: str
    enable_research: bool
    max_alternatives: int
    github_priority_repos: list[str]
    github_deferred_repos: list[str]
    github_source_folder: str
    github_priority_folder: str
    github_deferred_folder: str
    github_low_folder: str
    data_dir: Path


def _required(name: str) -> str:
    val = os.getenv(name, "").strip()
    if not val:
        raise ValueError(f"Missing required env var: {name}")
    return val


def _optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _csv_list(name: str) -> list[str]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return []
    return [item.strip().lower() for item in raw.split(",") if item.strip()]


def _load_app_only_mailbox_config(prefix: str) -> AppOnlyMailboxConfig:
    return AppOnlyMailboxConfig(
        tenant_id=_required(f"{prefix}_AZURE_TENANT_ID"),
        client_id=_required(f"{prefix}_AZURE_CLIENT_ID"),
        service_principal_object_id=_required(f"{prefix}_SERVICE_PRINCIPAL_OBJECT_ID"),
        cert_path=Path(_required(f"{prefix}_CERT_PATH")).expanduser(),
        key_path=Path(_required(f"{prefix}_KEY_PATH")).expanduser(),
        cert_thumbprint=_required(f"{prefix}_CERT_THUMBPRINT"),
        mailbox_user_id=_required(f"{prefix}_MAILBOX_USER_ID"),
        from_address=_optional(os.getenv(f"{prefix}_FROM_ADDRESS")),
        scope_name=_optional(os.getenv(f"{prefix}_SCOPE_NAME")),
        scope_tag=_optional(os.getenv(f"{prefix}_SCOPE_TAG")),
    )


def load_settings() -> Settings:
    load_dotenv()
    data_dir = Path(os.getenv("DATA_DIR", "./data")).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)

    return Settings(
        allow_send=os.getenv("ALLOW_SEND", "false").lower() == "true",
        lookback_minutes=int(os.getenv("POLL_LOOKBACK_MINUTES", "60")),
        top_n=int(os.getenv("TOP_N", "15")),
        reply_tone=os.getenv("REPLY_TONE", "friendly").strip().lower(),
        reply_detail_level=os.getenv("REPLY_DETAIL_LEVEL", "standard").strip().lower(),
        preference_profile=os.getenv("PREFERENCE_PROFILE", "balanced").strip().lower(),
        enable_research=os.getenv("ENABLE_RESEARCH", "true").strip().lower() == "true",
        max_alternatives=int(os.getenv("MAX_ALTERNATIVES", "3")),
        github_priority_repos=_csv_list("GITHUB_PRIORITY_REPOS"),
        github_deferred_repos=_csv_list("GITHUB_DEFERRED_REPOS"),
        github_source_folder=os.getenv("GITHUB_SOURCE_FOLDER", "Github Notifications").strip(),
        github_priority_folder=os.getenv("GITHUB_PRIORITY_FOLDER", "Priority").strip(),
        github_deferred_folder=os.getenv("GITHUB_DEFERRED_FOLDER", "Deferred").strip(),
        github_low_folder=os.getenv("GITHUB_LOW_FOLDER", "Low").strip(),
        data_dir=data_dir,
    )


def load_triage_app_only_config() -> AppOnlyMailboxConfig:
    load_dotenv()
    return _load_app_only_mailbox_config("TRIAGE")


def load_shared_app_only_config() -> AppOnlyMailboxConfig:
    load_dotenv()
    return _load_app_only_mailbox_config("SHARED")
