"""REST authentication client for Virtual Mic Node.js server."""

from __future__ import annotations

from dataclasses import dataclass
import requests

from .config import AppConfig, current_platform_name


class AuthError(Exception):
    def __init__(self, message: str, code: str = "AUTH_ERROR", status: int = 0):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class AuthSession:
    user_id: str
    email: str
    display_name: str
    access_token: str
    refresh_token: str


def normalize_server_url(url: str) -> str:
    cleaned = (url or "").strip().rstrip("/")
    if cleaned and not cleaned.startswith(("http://", "https://")):
        cleaned = "http://" + cleaned
    return cleaned


class AuthClient:
    def __init__(self, timeout_sec: float = 12.0):
        self.timeout_sec = timeout_sec

    def _post(self, server_url: str, path: str, payload: dict) -> dict:
        base = normalize_server_url(server_url)
        try:
            resp = requests.post(
                f"{base}{path}",
                json=payload,
                timeout=self.timeout_sec,
            )
        except requests.RequestException as exc:
            raise AuthError(f"Cannot reach server ({base}): {exc}", code="NETWORK_ERROR") from exc

        try:
            data = resp.json()
        except ValueError:
            data = {}

        if not resp.ok:
            msg = data.get("message") or f"Server returned HTTP {resp.status_code}"
            code = data.get("error") or "HTTP_ERROR"
            raise AuthError(msg, code=code, status=resp.status_code)
        return data

    def register(self, cfg: AppConfig, email: str, password: str, display_name: str) -> AuthSession:
        data = self._post(
            cfg.server_url,
            "/api/auth/register",
            {
                "email": email.strip(),
                "password": password,
                "displayName": display_name.strip(),
                "deviceId": cfg.device_id,
                "deviceName": cfg.device_name,
                "platform": current_platform_name(),
            },
        )
        return self._to_session(data)

    def login(self, cfg: AppConfig, email: str, password: str) -> AuthSession:
        data = self._post(
            cfg.server_url,
            "/api/auth/login",
            {
                "email": email.strip(),
                "password": password,
                "deviceId": cfg.device_id,
                "deviceName": cfg.device_name,
                "platform": current_platform_name(),
            },
        )
        return self._to_session(data)

    def refresh(self, cfg: AppConfig) -> AuthSession:
        if not cfg.refresh_token:
            raise AuthError("No refresh token saved.", code="REFRESH_INVALID", status=401)
        data = self._post(
            cfg.server_url,
            "/api/auth/refresh",
            {
                "refreshToken": cfg.refresh_token,
                "deviceId": cfg.device_id,
                "deviceName": cfg.device_name,
                "platform": current_platform_name(),
            },
        )
        return self._to_session(data)

    def _authed_post(self, cfg: AppConfig, path: str, payload: dict) -> dict:
        base = normalize_server_url(cfg.server_url)
        try:
            resp = requests.post(
                f"{base}{path}",
                json=payload,
                headers={"Authorization": f"Bearer {cfg.access_token}"},
                timeout=self.timeout_sec,
            )
        except requests.RequestException as exc:
            raise AuthError(f"Cannot reach server ({base}): {exc}", code="NETWORK_ERROR") from exc

        try:
            data = resp.json()
        except ValueError:
            data = {}

        if not resp.ok:
            msg = data.get("message") or f"Server returned HTTP {resp.status_code}"
            code = data.get("error") or "HTTP_ERROR"
            raise AuthError(msg, code=code, status=resp.status_code)
        return data

    def block_device(self, cfg: AppConfig, device_id: str) -> dict:
        return self._authed_post(cfg, "/api/devices/block", {"deviceId": device_id})

    def unblock_device(self, cfg: AppConfig, device_id: str) -> dict:
        return self._authed_post(cfg, "/api/devices/unblock", {"deviceId": device_id})

    def remove_device(self, cfg: AppConfig, device_id: str) -> dict:
        return self._authed_post(cfg, "/api/devices/remove", {"deviceId": device_id})

    def logout(self, cfg: AppConfig) -> None:
        if not cfg.refresh_token:
            return
        try:
            self._post(cfg.server_url, "/api/auth/logout", {"refreshToken": cfg.refresh_token})
        except AuthError:
            pass

    @staticmethod
    def _to_session(data: dict) -> AuthSession:
        user = data.get("user") or {}
        return AuthSession(
            user_id=user.get("id", ""),
            email=user.get("email", ""),
            display_name=user.get("displayName", ""),
            access_token=data.get("accessToken", ""),
            refresh_token=data.get("refreshToken", ""),
        )
