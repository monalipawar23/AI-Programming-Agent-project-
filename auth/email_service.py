"""
auth/email_service.py
----------------------
Sends OTP emails over SMTP. Credentials are never hardcoded -- they are
read from Streamlit secrets (.streamlit/secrets.toml) first, falling
back to environment variables, e.g. for deployment platforms that don't
use secrets.toml.

Expected secrets.toml section:

    [smtp]
    host = "smtp.gmail.com"
    port = 587
    username = "you@example.com"
    password = "your-app-password"
    from_address = "you@example.com"   # optional, defaults to username
    from_name = "AI Programming Agent" # optional

Or environment variables: SMTP_HOST, SMTP_PORT, SMTP_USERNAME,
SMTP_PASSWORD, SMTP_FROM_ADDRESS, SMTP_FROM_NAME.
"""

import os
import ssl
import smtplib
from email.mime.text import MIMEText

import streamlit as st

from auth.security import OTP_VALIDITY_MINUTES


class EmailNotConfiguredError(Exception):
    """Raised when no SMTP credentials are available anywhere."""
    pass


def _get_smtp_config():
    """
    Read SMTP config from st.secrets first, then environment variables.
    Returns a dict, or raises EmailNotConfiguredError if nothing is set.
    """
    try:
        smtp_secrets = st.secrets["smtp"]
        config = {
            "host": smtp_secrets["host"],
            "port": int(smtp_secrets.get("port", 587)),
            "username": smtp_secrets["username"],
            "password": smtp_secrets["password"],
            "from_address": smtp_secrets.get("from_address", smtp_secrets["username"]),
            "from_name": smtp_secrets.get("from_name", "AI Programming Agent"),
        }
        return config
    except Exception:
        pass

    host = os.environ.get("SMTP_HOST")
    username = os.environ.get("SMTP_USERNAME")
    password = os.environ.get("SMTP_PASSWORD")

    if host and username and password:
        return {
            "host": host,
            "port": int(os.environ.get("SMTP_PORT", 587)),
            "username": username,
            "password": password,
            "from_address": os.environ.get("SMTP_FROM_ADDRESS", username),
            "from_name": os.environ.get("SMTP_FROM_NAME", "AI Programming Agent"),
        }

    raise EmailNotConfiguredError(
        "SMTP is not configured. Add a [smtp] section to .streamlit/secrets.toml "
        "or set SMTP_HOST / SMTP_USERNAME / SMTP_PASSWORD environment variables."
    )


def is_email_configured() -> bool:
    try:
        _get_smtp_config()
        return True
    except EmailNotConfiguredError:
        return False


def send_otp_email(to_email: str, otp_code: str):
    """
    Send the OTP code to `to_email`. Raises EmailNotConfiguredError if no
    SMTP credentials are set up anywhere, or smtplib exceptions on send
    failure -- callers should catch and show a friendly message.
    """
    config = _get_smtp_config()

    subject = "Your password reset code"
    body = (
        f"Hello,\n\n"
        f"Your one-time verification code is: {otp_code}\n\n"
        f"This code will expire in {OTP_VALIDITY_MINUTES} minutes. "
        f"If you didn't request a password reset, you can safely ignore this email.\n\n"
        f"-- AI Programming Agent"
    )

    message = MIMEText(body, "plain")
    message["Subject"] = subject
    message["From"] = f"{config['from_name']} <{config['from_address']}>"
    message["To"] = to_email

    context = ssl.create_default_context()

    with smtplib.SMTP(config["host"], config["port"], timeout=15) as server:
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(config["username"], config["password"])
        server.sendmail(config["from_address"], [to_email], message.as_string())