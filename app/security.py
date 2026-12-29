import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import UTC, datetime

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import get_settings

_ITERATIONS = 310_000
_DUMMY_SALT = base64.urlsafe_b64encode(b"rtrs-dummy-salt!").decode()
_DUMMY_DIGEST = base64.urlsafe_b64encode(hashlib.pbkdf2_hmac("sha256", b"not-a-real-password", b"rtrs-dummy-salt!", _ITERATIONS)).decode()
_DUMMY_PASSWORD_HASH = f"pbkdf2_sha256${_ITERATIONS}${_DUMMY_SALT}${_DUMMY_DIGEST}"


def hash_password(password: str) -> str:
    if len(password) < 12 or len(password) > 256:
        raise ValueError("Password must be between 12 and 256 characters.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(digest).decode()}"


def verify_password(password: str, encoded: str | None) -> bool:
    if not encoded:
        return False
    try:
        algorithm, iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.urlsafe_b64decode(salt), int(iterations))
        return hmac.compare_digest(base64.urlsafe_b64encode(actual).decode(), expected)
    except (ValueError, TypeError):
        return False


def serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="rtrs-session-v1")


def make_session(user_id: str, session_version: int) -> str:
    return serializer().dumps({"sub": user_id, "sv": session_version, "iat": int(datetime.now(UTC).timestamp())})


def read_session(token: str) -> dict | None:
    try:
        data = serializer().loads(token, max_age=get_settings().session_max_age_seconds)
        if not isinstance(data, dict) or not isinstance(data.get("sub"), str) or not isinstance(data.get("sv"), int):
            return None
        return data
    except (BadSignature, SignatureExpired):
        return None


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


class LoginRateLimiter:
    """Process-local sliding-window throttle for login attempts.

    The application is intentionally deployed with one Uvicorn worker; this limiter
    is not a substitute for an edge proxy/WAF in multi-instance deployments.
    """
    def __init__(self, max_attempts: int = 5, window_seconds: int = 900):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque:
        attempts = self._attempts[key]
        cutoff = now - self.window_seconds
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        return attempts

    def retry_after(self, key: str, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        with self._lock:
            attempts = self._prune(key, now)
            if not attempts:
                self._attempts.pop(key, None)
                return 0
            if len(attempts) < self.max_attempts:
                return 0
            return max(1, int(self.window_seconds - (now - attempts[0]) + 0.999))

    def record_failure(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            attempts = self._prune(key, now)
            attempts.append(now)

    def record_success(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


def login_rate_key(client_host: str | None, username: str) -> str:
    identity = f"{client_host or 'unknown'}\0{username.strip().lower()}".encode("utf-8", errors="replace")
    return hashlib.sha256(identity).hexdigest()
