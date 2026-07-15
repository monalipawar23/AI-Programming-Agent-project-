"""
auth/ui.py
----------
Renders the three pre-login screens (Sign In / Create Account / Forgot
Password) and wires them up to the database + security + email_service
modules. This is the only module app.py needs to call into.

Public entry point: show_auth_page()
"""

import sqlite3
from datetime import datetime, timezone

import streamlit as st

from auth import database as db
from auth.security import (
    hash_password,
    verify_password,
    validate_password_strength,
    is_valid_email,
    normalize_email,
    generate_otp,
    hash_otp,
    verify_otp,
    otp_expiry_timestamp,
    is_expired,
    OTP_VALIDITY_MINUTES,
)
from auth.email_service import send_otp_email, is_email_configured, EmailNotConfiguredError

APP_TITLE = "🤖 AI Programming Agent"


# ======================================================================
# Small helpers
# ======================================================================
def _init_state():
    defaults = {
        "auth_screen": "sign_in",       # sign_in | create_account | forgot_password
        "reset_stage": "request",       # request | verify | new_password
        "reset_email": "",
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _goto(screen: str):
    st.session_state.auth_screen = screen
    # Reset the forgot-password flow whenever we leave/enter it fresh.
    if screen == "forgot_password":
        st.session_state.reset_stage = "request"
        st.session_state.reset_email = ""
        st.session_state.password_reset_done = False
    if screen == "create_account":
        st.session_state.just_registered = False
    st.rerun()


def _password_requirements_caption():
    st.caption(
        "Password must be 8+ characters and include an uppercase letter, "
        "a lowercase letter, a number, and a special character."
    )


# ======================================================================
# Screen: Sign In
# ======================================================================
def _show_sign_in():
    st.markdown(f"### {APP_TITLE}")
    st.caption("Sign in to continue")

    with st.form("login_form"):
        email_input = st.text_input("Email", placeholder="you@example.com")
        password_input = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign In", type="primary", use_container_width=True)

    if submitted:
        email = normalize_email(email_input)

        if not is_valid_email(email):
            st.error("Please enter a valid email address.")
        else:
            locked, locked_until = db.is_locked_out(email)

            if locked:
                st.error(
                    "This account is temporarily locked due to too many failed "
                    "login attempts. Please try again later, or reset your password."
                )
            else:
                user = db.get_user_by_email(email)

                if user and verify_password(password_input, user["password_hash"]):
                    db.reset_failed_login(email)
                    st.session_state.authenticated = True
                    st.session_state.user_email = email
                    st.session_state.user_full_name = user["full_name"]
                    st.rerun()
                else:
                    if user:
                        remaining = db.record_failed_login(email)
                        if remaining <= 0:
                            st.error(
                                f"Too many failed attempts. This account is locked for "
                                f"{db.LOCKOUT_MINUTES} minutes."
                            )
                        else:
                            st.error(f"Incorrect email or password. {remaining} attempt(s) remaining.")
                    else:
                        # Same generic message for unknown emails, so we don't leak
                        # which emails are registered.
                        st.error("Incorrect email or password.")

    st.markdown("")
    link_col1, link_col2 = st.columns(2)
    with link_col1:
        if st.button("Forgot Password?", use_container_width=True):
            _goto("forgot_password")
    with link_col2:
        if st.button("Create an Account", use_container_width=True):
            _goto("create_account")


# ======================================================================
# Screen: Create Account
# ======================================================================
def _show_create_account():
    st.markdown(f"### {APP_TITLE}")
    st.caption("Create your account")

    with st.form("register_form"):
        full_name = st.text_input("Full Name", placeholder="Jane Doe")
        email_input = st.text_input("Email Address", placeholder="you@example.com")
        password = st.text_input("Password", type="password")
        confirm_password = st.text_input("Confirm Password", type="password")
        _password_requirements_caption()
        submitted = st.form_submit_button("Create Account", type="primary", use_container_width=True)

    if submitted:
        email = normalize_email(email_input)
        errors = []

        if not full_name or not full_name.strip():
            errors.append("Please enter your full name.")

        if not is_valid_email(email):
            errors.append("Please enter a valid email address.")

        errors.extend(validate_password_strength(password, confirm_password))

        if errors:
            for e in errors:
                st.error(e)
        elif db.email_exists(email):
            st.error("An account with this email already exists. Please sign in instead.")
        else:
            try:
                db.create_user(full_name.strip(), email, hash_password(password))
                st.session_state.just_registered = True
            except sqlite3.IntegrityError:
                # Handles the (rare) race where two requests register the same
                # email at almost the same instant.
                st.error("An account with this email already exists. Please sign in instead.")

    # Rendered from session_state (not just inside `if submitted`) so the
    # button below still works correctly on the rerun triggered by clicking it.
    if st.session_state.get("just_registered"):
        st.success("Account created successfully! You can now sign in.")
        if st.button("Go to Sign In", type="primary", use_container_width=True):
            st.session_state.just_registered = False
            _goto("sign_in")

    st.markdown("")
    if st.button("Already have an account? Sign In", use_container_width=True):
        _goto("sign_in")


# ======================================================================
# Screen: Forgot Password (3 stages: request -> verify -> new_password)
# ======================================================================
def _show_forgot_password():
    st.markdown(f"### {APP_TITLE}")
    st.caption("Reset your password")

    stage = st.session_state.reset_stage

    if stage == "request":
        _forgot_password_request_stage()
    elif stage == "verify":
        _forgot_password_verify_stage()
    elif stage == "new_password":
        _forgot_password_new_password_stage()

    st.markdown("")
    if st.button("Back to Sign In", use_container_width=True):
        _goto("sign_in")


def _forgot_password_request_stage():
    """Stage 1: ask for the registered email, generate + send OTP."""
    st.write("Enter your registered email address and we'll send you a verification code.")

    with st.form("forgot_request_form"):
        email_input = st.text_input("Email Address", placeholder="you@example.com")
        submitted = st.form_submit_button("Send Verification Code", type="primary", use_container_width=True)

    if submitted:
        email = normalize_email(email_input)

        if not is_valid_email(email):
            st.error("Please enter a valid email address.")
        elif not db.email_exists(email):
            st.error("No account found with this email address.")
        else:
            otp_code = generate_otp()
            db.create_otp(email, hash_otp(otp_code), otp_expiry_timestamp())
            st.session_state.reset_email = email

            try:
                send_otp_email(email, otp_code)
                # Note: don't call st.success() here -- st.rerun() immediately
                # aborts this render, so anything shown right before it is
                # never actually seen. Stash a one-time notice in session_state
                # and let the verify stage display it on its first render instead.
                st.session_state.otp_notice = ("success", f"A verification code has been sent to {email}.")
                st.session_state.reset_stage = "verify"
                st.rerun()
            except EmailNotConfiguredError:
                # Hackathon-friendly fallback: SMTP isn't set up, so show the
                # code directly instead of blocking the demo. Clearly labeled
                # as a demo-only fallback -- never do this in real production.
                st.session_state.otp_notice = (
                    "warning",
                    "⚠️ SMTP email is not configured for this deployment, so the "
                    "code can't be emailed. For demo purposes only, your code is: "
                    f"**{otp_code}** (add SMTP credentials in `.streamlit/secrets.toml` "
                    "to send this by email instead).",
                )
                st.session_state.reset_stage = "verify"
                st.rerun()
            except Exception as e:
                st.error(f"Couldn't send the verification email: {e}")


def _forgot_password_verify_stage():
    """Stage 2: verify the 6-digit OTP the user received."""
    email = st.session_state.reset_email

    # One-time notice set by the request stage (see comment there for why this
    # isn't just shown inline before st.rerun()).
    notice = st.session_state.pop("otp_notice", None)
    if notice:
        kind, message = notice
        getattr(st, kind)(message)

    st.write(f"Enter the 6-digit code sent to **{email}**.")
    st.caption(f"The code expires {OTP_VALIDITY_MINUTES} minutes after it was sent.")

    with st.form("forgot_verify_form"):
        otp_input = st.text_input("Verification Code", max_chars=6, placeholder="123456")
        submitted = st.form_submit_button("Verify Code", type="primary", use_container_width=True)

    if submitted:
        otp_record = db.get_latest_otp(email)

        if not otp_record:
            st.error("No verification code found. Please request a new one.")
        elif is_expired(otp_record["expires_at"]):
            st.error("This code has expired. Please request a new one.")
        elif not verify_otp((otp_input or "").strip(), otp_record["otp_hash"]):
            st.error("Incorrect verification code. Please try again.")
        else:
            db.mark_otp_used(otp_record["id"])
            st.session_state.reset_stage = "new_password"
            st.rerun()

    if st.button("Resend Code"):
        st.session_state.reset_stage = "request"
        st.rerun()


def _forgot_password_new_password_stage():
    """Stage 3: OTP verified -- let the user set a new password."""
    email = st.session_state.reset_email
    st.write(f"Set a new password for **{email}**.")

    with st.form("forgot_new_password_form"):
        new_password = st.text_input("New Password", type="password")
        confirm_password = st.text_input("Confirm New Password", type="password")
        _password_requirements_caption()
        submitted = st.form_submit_button("Reset Password", type="primary", use_container_width=True)

    if submitted:
        errors = validate_password_strength(new_password, confirm_password)

        if errors:
            for e in errors:
                st.error(e)
        else:
            db.update_password(email, hash_password(new_password))
            st.session_state.password_reset_done = True

    # Rendered from session_state (not just inside `if submitted`) so the
    # button below still works correctly on the rerun triggered by clicking it.
    if st.session_state.get("password_reset_done"):
        st.success("Your password has been reset successfully. You can now sign in.")
        if st.button("Go to Sign In", type="primary", use_container_width=True):
            st.session_state.password_reset_done = False
            st.session_state.reset_stage = "request"
            st.session_state.reset_email = ""
            _goto("sign_in")


# ======================================================================
# Public entry point
# ======================================================================
def show_auth_page():
    """Renders whichever of the three auth screens is currently active."""
    _init_state()

    st.markdown("<br><br>", unsafe_allow_html=True)
    _, center_col, _ = st.columns([1, 1.3, 1])

    with center_col:
        screen = st.session_state.auth_screen

        if screen == "create_account":
            _show_create_account()
        elif screen == "forgot_password":
            _show_forgot_password()
        else:
            _show_sign_in()