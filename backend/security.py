"""Password hashing + JWT token utilities."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import bcrypt
from jose import JWTError, jwt

from backend.config import get_settings


def hash_password(plain: str) -> str:
    """Bcrypt hash (12 rounds). Χρησιμοποιούμε το bcrypt πακέτο ΑΠΕΥΘΕΙΑΣ:
    το passlib είναι ασύμβατο με bcrypt >= 4.1 (σπάει το backend detection
    και κάθε hash ρίχνει ValueError «password cannot be longer than 72
    bytes»). Το όριο των 72 bytes του bcrypt το κόβουμε εμείς νωρίς.
    """
    data = plain.encode("utf-8")[:72]
    return bcrypt.hashpw(data, bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8")[:72], hashed.encode("utf-8"))
    except Exception:
        return False


def create_access_token(
    subject: str,
    extra: dict | None = None,
    *,
    token_version: int = 0,
    ttl_minutes: int | None = None,
) -> tuple[str, int]:
    s = get_settings()
    expires_delta = timedelta(minutes=ttl_minutes or s.jwt_expire_min)
    now = datetime.now(timezone.utc)
    payload: dict = {
        "sub": subject,
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
        # Server-side revocation: logout αυξάνει users.token_version →
        # ΟΛΑ τα παλιά tokens γίνονται invalid αμέσως.
        "tv": int(token_version or 0),
    }
    if extra:
        payload.update(extra)
    token = jwt.encode(payload, s.app_secret_key, algorithm=s.jwt_algorithm)
    return token, int(expires_delta.total_seconds())


def decode_token(token: str) -> dict:
    s = get_settings()
    try:
        return jwt.decode(token, s.app_secret_key, algorithms=[s.jwt_algorithm])
    except JWTError as e:
        raise ValueError(f"Invalid token: {e}") from e
