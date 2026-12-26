"""Centralized creator links for VidaPilot Support / Donate and Custom Tool inquiries."""

from __future__ import annotations

from typing import Tuple
from urllib.parse import quote


CREATOR_WORK_EMAIL = "francisdeliso28@gmail.com"
CREATOR_SUPPORT_URL = "https://francisdeliso8.gumroad.com/l/support-vidapilot"

# Supporters Wall of Fame (optional live GitHub Pages JSON URL + local fallback)
# Example entry: {"name": "Alex", "tier": "Legend"}
# Tiers: Legend ($5,000), Diamond ($1,000), Gold ($500), Backer ($100), Supporter ($50)
SUPPORTERS_URL = "https://jamiidels.github.io/vidapilot/supporters.json"
WEBSITE_SUPPORTERS_URL = "https://jamiidels.github.io/vidapilot/#supporters"
LOCAL_SUPPORTERS: list[dict] = []

# VidaPilot Pro ($10 one-time) & Team / Studio ($29 one-time) — zero-server license verification
PRO_CHECKOUT_URL = "https://francisdeliso8.gumroad.com/l/vidapilot-pro"
TEAM_CHECKOUT_URL = "https://francisdeliso8.gumroad.com/l/vidapilot-team"
LICENSE_PROVIDER = "gumroad"
GUMROAD_PRODUCT_ID = "cqfQNL4ZdPC7aaq80D6azw=="
GUMROAD_TEAM_PRODUCT_ID = "W9mUkAeqr16Nhp7-400l0A=="
LEMONSQUEEZY_INSTANCE_NAME = "VidaPilot-Windows"

CUSTOM_TOOL_SUBJECT = "VidaPilot — Custom AI / Automation Tool Request"
CUSTOM_TOOL_BRIEF_TEMPLATE = (
    "Hi Francis! I'd like to request a custom automation tool.\n\n"
    "1. Apps or websites to automate:\n"
    "2. Steps you currently do manually:\n"
    "3. Goal / timeline:\n"
)


def is_placeholder_support_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return (not u) or ("yourhandle" in u) or (not u.startswith("https://"))


def is_placeholder_email(email: str) -> bool:
    e = (email or "").strip().lower()
    return (not e) or ("your-work-email@example.com" in e) or ("@" not in e)


def build_mailto_url(email: str) -> str:
    clean_email = (email or CREATOR_WORK_EMAIL).strip()
    return (
        f"mailto:{clean_email}"
        f"?subject={quote(CUSTOM_TOOL_SUBJECT)}"
        f"&body={quote(CUSTOM_TOOL_BRIEF_TEMPLATE)}"
    )


def load_creator_links(config_dict: dict | None = None) -> Tuple[str, str]:
    """Return (support_url, work_email) allowing optional config.json overrides."""
    cfg = config_dict or {}
    support_url = str(cfg.get("support_url") or CREATOR_SUPPORT_URL).strip()
    work_email = str(cfg.get("work_email") or CREATOR_WORK_EMAIL).strip()
    return support_url, work_email
