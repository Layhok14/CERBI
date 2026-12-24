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
import string
from pathlib import Path
from typing import Any, Final

import streamlit as st

from cerbi.ui import components as ui

ADMIN_SESSION_KEY: Final[str] = "_cerbi_admin_user"
_SCRYPT_N: Final[int] = 2**14
_SCRYPT_R: Final[int] = 8
_SCRYPT_P: Final[int] = 1
_SCRYPT_DKLEN: Final[int] = 32
_HASH_PREFIX: Final[str] = "scrypt"
MIN_PASSWORD_LENGTH: Final[int] = 12
_SPECIAL_CHARS: Final[str] = "!@#$%^&*()-_=+"


def password_policy_checks(password: str) -> list[tuple[str, bool]]:
    """Return `(rule_description, passed)` checks for a new admin password."""
    return [
        (f"At least {MIN_PASSWORD_LENGTH} characters", len(password) >= MIN_PASSWORD_LENGTH),
        ("At least one uppercase letter", any(ch.isupper() for ch in password)),
        ("At least one lowercase letter", any(ch.islower() for ch in password)),
        ("At least one digit", any(ch.isdigit() for ch in password)),
        (
            "At least one special character",
            any(not ch.isalnum() and not ch.isspace() for ch in password),
        ),
        ("No spaces", not any(ch.isspace() for ch in password)),
    ]


def validate_password_strength(password: str) -> list[str]:
    """Return policy violations for a new admin password (empty list when valid)."""
    return [label for label, passed in password_policy_checks(password) if not passed]


def generate_strong_password(length: int = 16) -> str:
    """Generate a random password meeting every rule in `password_policy_checks`."""
    target_len = max(length, MIN_PASSWORD_LENGTH)
    rng = secrets.SystemRandom()
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice(_SPECIAL_CHARS),
    ]
    alphabet = string.ascii_letters + string.digits + _SPECIAL_CHARS
    chars.extend(secrets.choice(alphabet) for _ in range(target_len - len(chars)))
    rng.shuffle(chars)
    return "".join(chars)


def write_admin_env(
    username: str,
    password: str,
    password_hash: str,
    env_path: Path = Path(".env"),
) -> Path:
    """Upsert `ADMIN_USERNAME`, `ADMIN_PASSWORD`, and `ADMIN_PASSWORD_HASH` in `.env`."""
    updates = {
        "ADMIN_USERNAME": username.strip(),
        "ADMIN_PASSWORD": password,
        "ADMIN_PASSWORD_HASH": password_hash,
    }
    lines: list[str] = (
        env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    )
    seen: set[str] = set()
    updated_lines: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in updates:
            updated_lines.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            updated_lines.append(line)
    missing = [key for key in updates if key not in seen]
    if missing:
        if updated_lines and updated_lines[-1].strip():
            updated_lines.append("")
        for key in missing:
            updated_lines.append(f"{key}={updates[key]}")
    env_path.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")
    return env_path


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


def render_admin_login_gate(cfg: Any | None = None, *, active: str = "Health & CDC") -> bool:
    """Render the admin sign-in form when unauthenticated.

    Returns True if the current session is authenticated and the caller may render the
    admin workspace; returns False otherwise.
    """
    if is_admin_authenticated():
        return True

    ui.render_sidebar_shell(
        active=active,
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
            "Admin Sign In</h1></div>",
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


def _print_policy_checklist(password: str) -> bool:
    checks = password_policy_checks(password)
    for label, passed in checks:
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {label}")
    return all(passed for _, passed in checks)


def main() -> None:
    """Interactive CLI helper: configure admin username/password and save to `.env`."""
    raw_user = input("Admin username [admin]: ").strip()
    username = raw_user or "admin"

    while True:
        password = getpass.getpass("Admin password (press Enter to auto-generate): ")
        if not password:
            password = generate_strong_password()
            print(f"\nGenerated password: {password}")
            _print_policy_checklist(password)
            break
        if _print_policy_checklist(password):
            confirm = getpass.getpass("Confirm password: ")
            if password == confirm:
                break
            print("Passwords do not match. Try again.\n")
        else:
            print("Password does not meet all rules. Try again.\n")

    password_hash = hash_password(password)
    env_path = write_admin_env(username, password, password_hash)
    print(f"\nUpdated {env_path} with ADMIN_USERNAME, ADMIN_PASSWORD, and ADMIN_PASSWORD_HASH.")
    print("Restart Streamlit to load the new admin credentials.")


if __name__ == "__main__":
    main()
