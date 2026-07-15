"""
auth/security.py
-----------------
Password hashing (bcrypt), password strength validation, and OTP
generation/verification helpers.

Nothing in this file touches Streamlit or SQLite directly -- it's kept
pure so it's easy to unit test.
"""

import re
import secrets
import hashlib
from datetime import datetime, timedelta, timezone

import bcrypt

# --------------------------------------------------------------------
# Password hashing (bcrypt)
# --------------------------------------------------------------------
# bcrypt has a hard 72-byte input limit -- silently truncates beyond that.
# We guard against it explicitly instead of letting it happen silently.
_BCRYPT_MAX_BYTES = 72


def hash_password(plain_password: str) -> str:
    """
    Hash a plaintext password with bcrypt (includes a random salt).
    Returns a UTF-8 string safe to store in SQLite.
    """
    pw_bytes = plain_password.encode("utf-8")[:_BCRYPT_MAX_BYTES]
    hashed = bcrypt.hashpw(pw_bytes, bcrypt.gensalt(rounds=12))
    return hashed.decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Check a plaintext password against a stored bcrypt hash."""
    try:
        pw_bytes = plain_password.encode("utf-8")[:_BCRYPT_MAX_BYTES]
        return bcrypt.checkpw(pw_bytes, password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        # Malformed/legacy hash -- treat as "does not match" rather than crash.
        return False


# --------------------------------------------------------------------
# Password strength validation
# --------------------------------------------------------------------
MIN_PASSWORD_LENGTH = 8

_SPECIAL_CHARS = re.compile(r"[!@#$%^&*()_+\-=\[\]{};':\"\\|,.<>/?`~]")


def validate_password_strength(password: str, confirm_password: str = None) -> list:
    """
    Validate password strength. Returns a list of human-readable error
    messages -- an EMPTY list means the password is acceptable.
    """
    errors = []

    if len(password) < MIN_PASSWORD_LENGTH:
        errors.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")

    if not re.search(r"[A-Z]", password):
        errors.append("Password must contain at least one uppercase letter.")

    if not re.search(r"[a-z]", password):
        errors.append("Password must contain at least one lowercase letter.")

    if not re.search(r"[0-9]", password):
        errors.append("Password must contain at least one number.")

    if not _SPECIAL_CHARS.search(password):
        errors.append("Password must contain at least one special character.")

    if confirm_password is not None and password != confirm_password:
        errors.append("Passwords do not match.")

    return errors


# --------------------------------------------------------------------
# Email validation
# --------------------------------------------------------------------
_EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def is_valid_email(email: str) -> bool:
    return bool(_EMAIL_PATTERN.match((email or "").strip()))


def normalize_email(email: str) -> str:
    """Emails are matched case-insensitively; always store/compare lowercase."""
    return (email or "").strip().lower()


# --------------------------------------------------------------------
# OTP (One-Time Password) generation for password reset
# --------------------------------------------------------------------
OTP_LENGTH = 6
OTP_VALIDITY_MINUTES = 5


def generate_otp() -> str:
    """Cryptographically secure random 6-digit OTP (zero-padded)."""
    return f"{secrets.randbelow(10 ** OTP_LENGTH):0{OTP_LENGTH}d}"


def hash_otp(otp_code: str) -> str:
    """
    OTPs are short-lived (5 min) and short (6 digits), so a fast SHA-256
    hash is sufficient here -- we still never store them in plain text.
    """
    return hashlib.sha256(otp_code.encode("utf-8")).hexdigest()


def verify_otp(otp_code: str, otp_hash: str) -> bool:
    return secrets.compare_digest(hash_otp(otp_code), otp_hash)


def otp_expiry_timestamp() -> str:
    """Returns an ISO-8601 UTC timestamp OTP_VALIDITY_MINUTES from now."""
    expiry = datetime.now(timezone.utc) + timedelta(minutes=OTP_VALIDITY_MINUTES)
    return expiry.isoformat()


def is_expired(iso_timestamp: str) -> bool:
    expiry = datetime.fromisoformat(iso_timestamp)
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) > expiry