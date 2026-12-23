"""Session-based admin sign-in helpers for the CERBI Data Management page.

Passwords are verified with stdlib `hashlib.scrypt` and `hmac.compare_digest` so no extra
cryptography dependency is required. Configure `ADMIN_USERNAME` and `ADMIN_PASSWORD_HASH`
(recommended, generated via `python -m cerbi.ui.auth`) or `ADMIN_PASSWORD` in `.env`.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import secrets
from typing import Any, Final

import streamlit as st

from cerbi.ui import components as ui

ADMIN_SESSION_KEY: Final[str] = "_cerbi_admin_user"
_SCRYPT_N: Final[int] = 2**14
_SCRYPT_R: Final[int] = 8
_SCRYPT_P: Final[int] = 1
_SCRYPT_DKLEN: Final[int] = 32
_HASH_PREFIX: Final[str] = "scrypt"


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    """Return a salted scrypt password hash formatted as `scrypt$<salt_hex>$<digest_hex>`."""
    raw_salt = secrets.token_bytes(16) if salt is None else salt
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=raw_salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"{_HASH_PREFIX}${raw_salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify `password` against a hash created by `hash_password` in constant time."""
    parts = stored_hash.strip().split("$")
    if len(parts) != 3 or parts[0] != _HASH_PREFIX:
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    candidate = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=len(expected),
    )
    return hmac.compare_digest(candidate, expected)


def _get_settings() -> Any:
    from cerbi.config import settings

    return settings


def is_admin_auth_configured(cfg: Any | None = None) -> bool:
    """Return True when an admin password hash or password is set in configuration."""
    resolved = _get_settings() if cfg is None else cfg
    return bool(
        str(getattr(resolved, "admin_password_hash", "") or "").strip()
        or str(getattr(resolved, "admin_password", "") or "").strip()
    )


def verify_admin_credentials(username: str, password: str, cfg: Any | None = None) -> bool:
    """Check submitted username and password against configured admin credentials."""
    resolved = _get_settings() if cfg is None else cfg
    if not is_admin_auth_configured(resolved):
        return False
    expected_user = str(getattr(resolved, "admin_username", "admin") or "").strip()
    if not hmac.compare_digest(username.strip().encode("utf-8"), expected_user.encode("utf-8")):
        return False

    stored_hash = str(getattr(resolved, "admin_password_hash", "") or "").strip()
    if stored_hash:
        return verify_password(password, stored_hash)

    plain_password = str(getattr(resolved, "admin_password", "") or "")
    return bool(plain_password) and hmac.compare_digest(
        password.encode("utf-8"), plain_password.encode("utf-8")
    )


def is_admin_authenticated() -> bool:
    """Return True when the current Streamlit session is signed in as admin."""
    return bool(st.session_state.get(ADMIN_SESSION_KEY))


def sign_out_admin() -> None:
    """Clear the admin authentication state for the current session."""
    st.session_state.pop(ADMIN_SESSION_KEY, None)


def render_admin_signout_button() -> None:
    """Render a quiet sign-out control in the admin sidebar."""
    if not st.session_state.get(ADMIN_SESSION_KEY):
        return
    if st.sidebar.button("Sign out", key="admin_sign_out", use_container_width=True):
        sign_out_admin()
        st.rerun()


def render_admin_login_gate(cfg: Any | None = None) -> bool:
    """Render the admin sign-in form when unauthenticated.

    Returns True if the current session is authenticated and the caller may render the
    admin workspace; returns False otherwise.
    """
    if is_admin_authenticated():
        return True

    ui.render_sidebar_shell(
        active="Data Management",
        groups=ui.ADMIN_NAV_GROUPS,
        footer=ui.ADMIN_FOOTER,
        brand_sub="Admin Operations",
    )
    resolved = _get_settings() if cfg is None else cfg
    _, center, _ = st.columns([1, 1.3, 1])
    with center:
        st.markdown(
            '<div style="text-align:center;padding:3rem 0 1rem;">'
            f'<h1 style="margin:0;color:{ui.COLORS["text_primary"]};font-size:28px;">'
            "Admin Sign In</h1>"
            f'<p style="margin:8px 0 0;color:{ui.COLORS["text_secondary"]};font-size:14px;">'
            "Manage datasets, uploads, and pipeline health.</p></div>",
            unsafe_allow_html=True,
        )
        if not is_admin_auth_configured(resolved):
            st.warning(
                "Admin sign-in is not configured. Set `ADMIN_PASSWORD_HASH` in `.env` "
                "(generate one with `uv run --offline python -m cerbi.ui.auth`) and reload."
            )
            return False

        with st.form("admin_login_form", clear_on_submit=False):
            username = st.text_input("Username", key="admin_login_username")
            password = st.text_input("Password", type="password", key="admin_login_password")
            submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
        if submitted:
            if verify_admin_credentials(username, password, resolved):
                st.session_state[ADMIN_SESSION_KEY] = username.strip()
                st.session_state.pop("admin_login_password", None)
                st.rerun()
            else:
                st.error("Invalid username or password.")
    return False


def main() -> None:
    """CLI helper: prompt for an admin password and print its scrypt hash."""
    password = getpass.getpass("Admin password: ")
    confirm = getpass.getpass("Confirm password: ")
    if not password:
        raise SystemExit("Password cannot be empty.")
    if password != confirm:
        raise SystemExit("Passwords do not match.")
    print(hash_password(password))


if __name__ == "__main__":
    main()
