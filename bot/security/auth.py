"""Production operator authentication: PBKDF2-SHA256, signed HttpOnly sessions & rate limiting."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

PBKDF2_ITERATIONS = 200_000
SESSION_COOKIE_NAME = "octaviq_session"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    if not password or len(password) < 6:
        raise ValueError("Password minimal 6 karakter.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64url_encode(salt)}${_b64url_encode(dk)}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify plaintext password against stored PBKDF2 hash in constant time."""
    if not password or not stored_hash:
        return False
    try:
        scheme, iter_str, salt_b64, dk_b64 = stored_hash.strip().split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = _b64url_decode(salt_b64)
        expected_dk = _b64url_decode(dk_b64)
        actual_dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual_dk, expected_dk)
    except Exception:  # noqa: BLE001
        return False


def generate_secret_key() -> str:
    return secrets.token_urlsafe(48)


@dataclass
class AuthAttemptResult:
    ok: bool
    status: str  # "OK" | "INVALID" | "LOCKED" | "DISABLED"
    token: str = ""
    expires_at: int = 0
    retry_after_sec: int = 0
    message: str = ""


class AuthManager:
    """Manages operator credentials, signed stateless tokens, and per-IP login rate limits."""

    def __init__(
        self,
        enabled: bool = True,
        username: str = "",
        password_hash: str = "",
        secret_key: str = "",
        session_ttl_sec: int = 86400 * 7,
        max_failed_attempts: int = 5,
        lockout_window_sec: int = 300,
    ) -> None:
        self.enabled = bool(enabled)
        self.username = username.strip()
        self.password_hash = password_hash.strip()
        self.secret_key = secret_key.strip() or generate_secret_key()
        self.session_ttl_sec = int(session_ttl_sec)
        self.max_failed_attempts = int(max_failed_attempts)
        self.lockout_window_sec = int(lockout_window_sec)
        self._lock = threading.RLock()
        self._failed_by_ip: dict[str, deque[float]] = {}

    @property
    def is_configured(self) -> bool:
        return bool(self.username and self.password_hash)

    @property
    def is_enforced(self) -> bool:
        return bool(self.enabled and self.is_configured)

    def _password_fingerprint(self) -> str:
        """Short digest of password_hash so password rotation immediately invalidates old sessions."""
        return hashlib.sha256(self.password_hash.encode("utf-8")).hexdigest()[:12]

    def reconfigure(
        self,
        enabled: bool | None = None,
        username: str | None = None,
        password_hash: str | None = None,
        secret_key: str | None = None,
    ) -> None:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if username is not None:
                self.username = username.strip()
            if password_hash is not None:
                self.password_hash = password_hash.strip()
            if secret_key is not None and secret_key.strip():
                self.secret_key = secret_key.strip()

    def _prune_ip(self, ip: str, now: float) -> deque[float]:
        q = self._failed_by_ip.get(ip)
        if q is None:
            return deque()
        cutoff = now - self.lockout_window_sec
        while q and q[0] < cutoff:
            q.popleft()
        if not q:
            self._failed_by_ip.pop(ip, None)
            return deque()
        return q

    def _record_failure(self, ip: str, now: float) -> int:
        if len(self._failed_by_ip) >= 4096 and ip not in self._failed_by_ip:
            oldest = next(iter(self._failed_by_ip), None)
            if oldest is not None:
                self._failed_by_ip.pop(oldest, None)
        q = self._prune_ip(ip, now)
        q.append(now)
        self._failed_by_ip[ip] = q
        return len(q)

    def check_rate_limit(self, client_ip: str) -> tuple[bool, int]:
        now = time.time()
        with self._lock:
            q = self._prune_ip(client_ip, now)
            if len(q) >= self.max_failed_attempts:
                retry_after = max(1, int(self.lockout_window_sec - (now - q[0])))
                return False, retry_after
            return True, 0

    def authenticate(self, username: str, password: str, client_ip: str = "127.0.0.1") -> AuthAttemptResult:
        if not self.is_enforced:
            return AuthAttemptResult(ok=True, status="DISABLED", message="Autentikasi tidak aktif.")

        allowed, retry_after = self.check_rate_limit(client_ip)
        if not allowed:
            return AuthAttemptResult(
                ok=False,
                status="LOCKED",
                retry_after_sec=retry_after,
                message=f"Terlalu banyak percobaan gagal. Coba lagi dalam {retry_after} detik.",
            )

        user_ok = hmac.compare_digest(username.strip(), self.username)
        pass_ok = verify_password(password, self.password_hash)
        if not (user_ok and pass_ok):
            with self._lock:
                fail_count = self._record_failure(client_ip, time.time())
                remaining = max(0, self.max_failed_attempts - fail_count)
            return AuthAttemptResult(
                ok=False,
                status="INVALID",
                message=f"Username atau password salah. Sisa percobaan: {remaining}.",
            )

        with self._lock:
            self._failed_by_ip.pop(client_ip, None)

        token, exp = self.create_token(self.username)
        return AuthAttemptResult(
            ok=True,
            status="OK",
            token=token,
            expires_at=exp,
            message="Login berhasil.",
        )

    def create_token(self, username: str) -> tuple[str, int]:
        now = int(time.time())
        exp = now + self.session_ttl_sec
        payload = {
            "sub": username,
            "iat": now,
            "exp": exp,
            "jti": secrets.token_hex(8),
            "v": self._password_fingerprint(),
        }
        payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        payload_b64 = _b64url_encode(payload_bytes)
        sig = hmac.new(
            self.secret_key.encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).digest()
        return f"{payload_b64}.{_b64url_encode(sig)}", exp

    def verify_token(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        try:
            payload_b64, sig_b64 = token.strip().split(".", 1)
            expected_sig = hmac.new(
                self.secret_key.encode("utf-8"),
                payload_b64.encode("ascii"),
                hashlib.sha256,
            ).digest()
            actual_sig = _b64url_decode(sig_b64)
            if not hmac.compare_digest(actual_sig, expected_sig):
                return None
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            if payload.get("sub") != self.username:
                return None
            if payload.get("v") != self._password_fingerprint():
                return None
            return payload
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def extract_token_from_headers_and_cookies(
        headers: Any,
        cookies: dict[str, str],
        query_params: Any | None = None,
        allow_query_token: bool = False,
    ) -> str | None:
        auth_header = headers.get("authorization") or headers.get("Authorization") or ""
        if auth_header.lower().startswith("bearer "):
            tok = auth_header[7:].strip()
            if tok:
                return tok
        cookie_tok = cookies.get(SESSION_COOKIE_NAME)
        if cookie_tok:
            return cookie_tok.strip()
        if allow_query_token and query_params is not None:
            q_tok = query_params.get("token")
            if q_tok:
                return str(q_tok).strip()
        return None
