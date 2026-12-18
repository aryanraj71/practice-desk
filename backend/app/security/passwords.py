"""Password hashing (Argon2id) and password policy."""
from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.api.errors import ApiError
from app.security.settings import get_security_settings

# argon2-cffi defaults are RFC 9106 "low memory" Argon2id parameters.
_hasher = PasswordHasher()

# Verified against when the e-mail is unknown so that response time does not reveal
# whether an account exists.
_DUMMY_HASH = _hasher.hash("practice-desk-timing-equaliser")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def validate_password_policy(password: str, *, email: str | None = None) -> None:
    s = get_security_settings()
    problems: list[str] = []
    if len(password) < s.password_min_length:
        problems.append(f"Use at least {s.password_min_length} characters.")
    if len(password) > s.password_max_length:
        problems.append(f"Use at most {s.password_max_length} characters.")
    if password.strip() != password or not password.strip():
        problems.append("Password must not start or end with whitespace.")
    if email and password.lower() == email.lower():
        problems.append("Password must not be your e-mail address.")
    if len(set(password)) < 4:
        problems.append("Password is too repetitive.")
    if problems:
        raise ApiError(422, "weak_password", problems[0], {"problems": problems})
