"""Zero-server License Manager for VidaPilot Pro (Lemon Squeezy & Gumroad ready).

Free Forever includes:
- Full OS mouse & keyboard control
- Browser DOM control & Set-of-Mark scanning
- Screen vision + Last-Click Crosshair
- Hardware kill-switches (F12, Ctrl+Alt+S, top-left corner slam)
- 1 active AI / MCP worker

VidaPilot Pro ($10 one-time) unlocks:
- Up to 5 simultaneous parallel AI workers & multi-tab virtual cursors
"""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

from .creator_config import (
    GUMROAD_PRODUCT_ID,
    GUMROAD_TEAM_PRODUCT_ID,
    LEMONSQUEEZY_INSTANCE_NAME,
    LICENSE_PROVIDER,
)
from .paths import get_data_dir


FREE_MAX_WORKERS = 1
PRO_MAX_WORKERS = 5


def _mask_key(key: str) -> str:
    clean = (key or "").strip()
    if len(clean) <= 8:
        return "••••"
    return f"{clean[:4]}••••{clean[-4:]}"


class LicenseManager:
    """Persists and verifies optional VidaPilot Pro license keys locally."""

    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else get_data_dir()
        self.license_path = self.base_dir / "license.json"
        self._lock = threading.RLock()
        self._state = self._load()

    def _default_state(self) -> dict:
        return {
            "tier": "free",
            "active": False,
            "max_ai_workers": FREE_MAX_WORKERS,
            "provider": "",
            "masked_key": "",
            "license_key": "",
            "instance_id": "",
            "activated_at": "",
        }

    def _load(self) -> dict:
        if not self.license_path.exists():
            return self._default_state()
        try:
            data = json.loads(self.license_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("active") is True and data.get("tier") == "pro":
                return {
                    **self._default_state(),
                    **data,
                    "max_ai_workers": int(data.get("max_ai_workers") or PRO_MAX_WORKERS),
                }
        except Exception:
            pass
        return self._default_state()

    def _save(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.license_path.write_text(json.dumps(self._state, indent=2), encoding="utf-8")

    @property
    def tier(self) -> str:
        with self._lock:
            return str(self._state.get("tier", "free"))

    @property
    def active(self) -> bool:
        with self._lock:
            return bool(self._state.get("active", False))

    @property
    def max_ai_workers(self) -> int:
        with self._lock:
            return int(self._state.get("max_ai_workers", FREE_MAX_WORKERS))

    def get_status(self) -> dict:
        with self._lock:
            is_pro = bool(self._state.get("active")) and self._state.get("tier") == "pro"
            custom_label = str(self._state.get("label") or "").strip()
            return {
                "tier": "pro" if is_pro else "free",
                "plan": str(self._state.get("plan") or ("pro" if is_pro else "free")),
                "active": is_pro,
                "max_ai_workers": int(self._state.get("max_ai_workers", PRO_MAX_WORKERS if is_pro else FREE_MAX_WORKERS)),
                "provider": str(self._state.get("provider", "")),
                "masked_key": str(self._state.get("masked_key", "")),
                "activated_at": str(self._state.get("activated_at", "")),
                "label": custom_label or (
                    f"Pro Active • Up to {PRO_MAX_WORKERS} Parallel AIs"
                    if is_pro
                    else "Free • 1 AI (Full OS Free)"
                ),
            }

    def activate(self, license_key: str, provider: Optional[str] = None) -> dict:
        clean_key = (license_key or "").strip()
        if len(clean_key) < 8:
            return {"ok": False, "error": "Please enter a valid license key (at least 8 characters)."}

        # Test-only offline path (explicitly gated by env var, disabled in normal runs)
        if os.environ.get("VIDAPILOT_ALLOW_DEV_KEYS") == "1" and clean_key.startswith("VP-TEST-"):
            is_team = clean_key.startswith("VP-TEST-TEAM-") or clean_key.startswith("VP-TEST-STUDIO-")
            plan_name = "team" if is_team else "pro"
            plan_label = (
                "Studio Active • Commercial 5-PC"
                if is_team
                else f"Pro Active • Up to {PRO_MAX_WORKERS} Parallel AIs"
            )
            with self._lock:
                self._state = {
                    "tier": "pro",
                    "plan": plan_name,
                    "label": plan_label,
                    "active": True,
                    "max_ai_workers": PRO_MAX_WORKERS,
                    "provider": "test",
                    "masked_key": _mask_key(clean_key),
                    "license_key": clean_key,
                    "instance_id": "test-local",
                    "activated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                }
                self._save()
            return {"ok": True, "license": self.get_status()}

        eff_provider = (provider or LICENSE_PROVIDER or "lemonsqueezy").strip().lower()
        if GUMROAD_PRODUCT_ID and provider is None:
            eff_provider = "gumroad"

        if eff_provider == "gumroad":
            return self._activate_gumroad(clean_key)
        return self._activate_lemonsqueezy(clean_key)

    def _verify_gumroad_product(self, product_id: str, clean_key: str) -> tuple[bool, dict, str]:
        form = urllib.parse.urlencode(
            {
                "product_id": product_id,
                "license_key": clean_key,
                "increment_uses_count": "true",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.gumroad.com/v2/licenses/verify",
            data=form,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                err_data = json.loads(exc.read().decode("utf-8", errors="replace"))
                msg = str(err_data.get("message") or err_data.get("error") or f"HTTP {exc.code}")
            except Exception:
                msg = f"HTTP {exc.code}"
            return (False, {}, f"Verification failed: {msg}")
        except Exception as exc:
            return (False, {}, f"Could not reach Gumroad license server: {exc}")

        if data.get("success") is not True:
            return (False, data, str(data.get("message") or "Invalid Gumroad license key."))
        return (True, data, "")

    def _activate_gumroad(self, clean_key: str) -> dict:
        candidates = []
        if GUMROAD_PRODUCT_ID:
            candidates.append((GUMROAD_PRODUCT_ID, "pro", f"Pro Active • Up to {PRO_MAX_WORKERS} Parallel AIs"))
        if GUMROAD_TEAM_PRODUCT_ID:
            candidates.append((GUMROAD_TEAM_PRODUCT_ID, "team", "Studio Active • Commercial 5-PC"))
        if not candidates:
            return {
                "ok": False,
                "error": "Gumroad product ID is not configured yet in creator_config.py.",
            }

        last_err = "Invalid Gumroad license key."
        matched_data = None
        matched_plan = "pro"
        matched_label = f"Pro Active • Up to {PRO_MAX_WORKERS} Parallel AIs"
        for pid, plan_name, plan_label in candidates:
            ok, data, err = self._verify_gumroad_product(pid, clean_key)
            if ok:
                matched_data = data
                matched_plan = plan_name
                matched_label = plan_label
                break
            last_err = err
            if "Could not reach Gumroad" in err:
                return {"ok": False, "error": err}

        if not matched_data:
            return {"ok": False, "error": last_err}

        purchase = matched_data.get("purchase") or {}
        if purchase.get("refunded") or purchase.get("chargebacked"):
            return {"ok": False, "error": "This license key has been refunded or revoked."}

        with self._lock:
            self._state = {
                "tier": "pro",
                "plan": matched_plan,
                "label": matched_label,
                "active": True,
                "max_ai_workers": PRO_MAX_WORKERS,
                "provider": "gumroad",
                "masked_key": _mask_key(clean_key),
                "license_key": clean_key,
                "instance_id": str(purchase.get("id", "")),
                "activated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            self._save()
        return {"ok": True, "license": self.get_status()}

    def _activate_lemonsqueezy(self, clean_key: str) -> dict:
        form = urllib.parse.urlencode(
            {
                "license_key": clean_key,
                "instance_name": LEMONSQUEEZY_INSTANCE_NAME,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.lemonsqueezy.com/v1/licenses/activate",
            data=form,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                err_data = json.loads(exc.read().decode("utf-8", errors="replace"))
                msg = str(err_data.get("error") or err_data.get("message") or f"HTTP {exc.code}")
            except Exception:
                msg = f"HTTP {exc.code}"
            return {"ok": False, "error": f"Verification failed: {msg}"}
        except Exception as exc:
            return {"ok": False, "error": f"Could not reach Lemon Squeezy license server: {exc}"}

        if not (data.get("activated") is True or data.get("valid") is True):
            return {"ok": False, "error": str(data.get("error") or "Invalid Lemon Squeezy license key.")}

        instance = data.get("instance") or {}
        with self._lock:
            self._state = {
                "tier": "pro",
                "active": True,
                "max_ai_workers": PRO_MAX_WORKERS,
                "provider": "lemonsqueezy",
                "masked_key": _mask_key(clean_key),
                "license_key": clean_key,
                "instance_id": str(instance.get("id", "")),
                "activated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            self._save()
        return {"ok": True, "license": self.get_status()}

    def deactivate(self) -> dict:
        with self._lock:
            self._state = self._default_state()
            if self.license_path.exists():
                try:
                    self.license_path.unlink()
                except Exception:
                    pass
        return {"ok": True, "license": self.get_status()}
