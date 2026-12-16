"""Session persistence and Qubo Cloud authentication helpers.

Shares `~/.qubopy_session.json` with the `qubopy` CLI so logging in from either
the browser UI or the terminal works seamlessly.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qubopy import QuboAuth
from qubopy.const import DEFAULT_DEVICE_ATTRIBUTE
from qubopy.exceptions import QuboError
from qubopy.models import TokenPayload

DEFAULT_SESSION_PATH = Path.home() / ".qubopy_session.json"


def _decode_jwt_exp(token: str) -> float | None:
    """Decode `exp` claim from a JWT without verifying signature."""
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return None
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))
        exp = data.get("exp")
        return float(exp) if exp is not None else None
    except Exception:
        return None


def _secure_write_json(path: Path, data: dict[str, Any]) -> None:
    """Atomically write JSON with 0600 permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


@dataclass
class PendingPhoneOtp:
    phone: str
    isd_code: str
    session_uuid: str
    device_id: str | None
    device_name: str
    created_at: float


class SessionManager:
    """Handles Qubo authentication (email+password & phone+OTP) and token storage."""

    def __init__(self, session_path: Path | None = None) -> None:
        self.session_path = session_path or DEFAULT_SESSION_PATH
        self._pending_otp: PendingPhoneOtp | None = None
        self._pending_profiles: list[dict[str, Any]] | None = None
        self._pending_auth: QuboAuth | None = None

    def load_session_dict(self) -> dict[str, Any] | None:
        if not self.session_path.exists():
            return None
        try:
            data = json.loads(self.session_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("accessToken"):
                return data
            return None
        except Exception:
            return None

    def save_session_dict(self, data: dict[str, Any]) -> None:
        _secure_write_json(self.session_path, data)

    def clear_session(self) -> None:
        if self.session_path.exists():
            try:
                self.session_path.unlink()
            except OSError:
                pass

    def build_auth(self) -> QuboAuth | None:
        """Create a QuboAuth populated from the stored session file, if any."""
        data = self.load_session_dict()
        if not data:
            return None
        auth = QuboAuth()
        auth.set_tokens(
            access_token=data["accessToken"],
            refresh_token=data.get("refreshToken"),
            user_uuid=data.get("uuid", ""),
            mqtt_password=data.get("mqttPassword"),
        )
        return auth

    def get_status(self) -> dict[str, Any]:
        """Return safe, non-secret status information for the UI."""
        data = self.load_session_dict()
        if not data:
            return {
                "authenticated": False,
                "session_file": str(self.session_path),
                "has_pending_otp": self._pending_otp is not None,
            }
        token = str(data.get("accessToken") or "")
        exp = _decode_jwt_exp(token)
        now = time.time()
        remaining = int(exp - now) if exp is not None else None
        has_refresh = bool(data.get("refreshToken"))
        return {
            "authenticated": True,
            "user_uuid": data.get("uuid", ""),
            "email": data.get("email"),
            "has_refresh_token": has_refresh,
            "session_type": "Refreshable" if has_refresh else "Short-lived (OTP)",
            "expires_at": exp,
            "seconds_remaining": remaining,
            "is_expired": (remaining is not None and remaining <= 0 and not has_refresh),
            "session_file": str(self.session_path),
        }

    async def login_email(
        self,
        email: str,
        password: str,
        device_name: str = "QuboStudio",
    ) -> dict[str, Any]:
        """Authenticate with email + password and persist session."""
        auth = QuboAuth()
        try:
            tokens = await auth.login_with_email(
                email.strip(), password, device_attribute=device_name or DEFAULT_DEVICE_ATTRIBUTE
            )
            self._persist_tokens(tokens, email=email.strip())
            return self.get_status()
        finally:
            await auth.close()

    async def request_phone_otp(
        self,
        phone: str,
        isd_code: str = "+91",
        device_name: str = "QuboStudio",
    ) -> dict[str, Any]:
        """Request SMS OTP for phone login."""
        clean_isd = isd_code.strip()
        if not clean_isd.startswith("+"):
            clean_isd = f"+{clean_isd}"
        clean_phone = phone.strip().lstrip("0")
        if self._pending_auth is not None:
            try:
                await self._pending_auth.close()
            except Exception:
                pass
        auth = QuboAuth()
        try:
            resp = await auth.request_phone_otp(
                clean_phone,
                isd_code=clean_isd,
                device_attribute=device_name or DEFAULT_DEVICE_ATTRIBUTE,
            )
            session_uuid = (
                resp.get("sessionUuid")
                or resp.get("sessionUUID")
                or resp.get("uuid")
                or resp.get("data", {}).get("sessionUuid")
                or resp.get("data", {}).get("sessionUUID")
                or ""
            )
            self._pending_otp = PendingPhoneOtp(
                phone=clean_phone,
                isd_code=clean_isd,
                session_uuid=str(session_uuid),
                device_id=getattr(auth, "device_id", None),
                device_name=device_name or DEFAULT_DEVICE_ATTRIBUTE,
                created_at=time.time(),
            )
            self._pending_profiles = None
            self._pending_auth = auth
            return {
                "otp_sent": True,
                "phone": clean_phone,
                "isd_code": clean_isd,
                "session_uuid_present": bool(session_uuid),
            }
        except Exception:
            await auth.close()
            raise

    async def verify_phone_otp(
        self,
        otp: str,
        profile_index: int | None = None,
        phone: str | None = None,
        isd_code: str | None = None,
    ) -> dict[str, Any]:
        """Verify SMS OTP. If multiple profiles exist and profile_index is None, returns choices."""
        pending = self._pending_otp
        if pending is None and not phone:
            raise QuboError("No pending OTP request. Request an SMS OTP first.")

        target_phone = (phone or (pending.phone if pending else "")).strip()
        target_isd = (isd_code or (pending.isd_code if pending else "+91")).strip()
        if not target_isd.startswith("+"):
            target_isd = f"+{target_isd}"
        session_uuid = pending.session_uuid if pending else None
        device_name = pending.device_name if pending else DEFAULT_DEVICE_ATTRIBUTE

        auth = self._pending_auth or QuboAuth(device_id=pending.device_id if pending else None)

        profiles = self._pending_profiles
        if profiles is None:
            profiles = await auth.get_phone_otp_profiles(
                target_phone,
                otp.strip(),
                isd_code=target_isd,
                session_uuid=session_uuid,
                device_attribute=device_name,
            )
            if not profiles:
                raise QuboError("No account profiles returned from OTP verification.")
            self._pending_profiles = profiles

        if len(profiles) > 1 and profile_index is None:
            return {
                "authenticated": False,
                "needs_profile_selection": True,
                "profiles": [
                    {
                        "index": idx,
                        "name": p.get("name", "Unknown"),
                        "email": p.get("email", ""),
                        "uuid": p.get("uuid") or p.get("userUUID") or p.get("userId", ""),
                    }
                    for idx, p in enumerate(profiles)
                ],
            }

        chosen_idx = auth.find_profile_index(profiles, profile_index=profile_index or 0)
        selected_profile = profiles[chosen_idx]
        tokens = auth.select_profile(profiles, profile_index=chosen_idx)

        if hasattr(auth, "finalize_phone_login"):
            try:
                res = auth.finalize_phone_login(selected_profile, device_attribute=device_name)
                if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
                    tokens = await res
                elif isinstance(res, TokenPayload):
                    tokens = res
            except Exception:
                pass

        self._persist_tokens(tokens, email=selected_profile.get("email"))
        self._pending_otp = None
        self._pending_profiles = None
        if self._pending_auth is not None:
            try:
                await self._pending_auth.close()
            except Exception:
                pass
            self._pending_auth = None
        else:
            await auth.close()
        return self.get_status()

    def _persist_tokens(self, tokens: TokenPayload, email: str | None = None) -> None:
        payload: dict[str, Any] = {
            "accessToken": tokens.access_token,
            "refreshToken": tokens.refresh_token,
            "uuid": tokens.user_uuid,
        }
        if email:
            payload["email"] = email
        if tokens.mqtt_password:
            payload["mqttPassword"] = tokens.mqtt_password
        self.save_session_dict(payload)
