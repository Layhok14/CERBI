"""Tests for Option A admin sign-in helpers and the Data Management login gate."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest
from test_config import REQUIRED_ENV_VARS

from cerbi.ui import auth

PAGE = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "cerbi"
    / "ui"
    / "pages"
    / "5_data_management.py"
)


@pytest.fixture()
def auth_env(monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", "")
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    if "cerbi.config" in sys.modules:
        importlib.reload(sys.modules["cerbi.config"])
    else:
        importlib.import_module("cerbi.config")
    yield monkeypatch


def test_hash_and_verify_password_round_trip() -> None:
    hashed = auth.hash_password("s3cr3t-pass!")
    assert hashed.startswith("scrypt$")
    assert "s3cr3t-pass!" not in hashed
    assert auth.verify_password("s3cr3t-pass!", hashed) is True
    assert auth.verify_password("wrong-pass", hashed) is False


def test_verify_password_rejects_malformed_hashes() -> None:
    assert auth.verify_password("anything", "") is False
    assert auth.verify_password("anything", "plain$abc$def") is False
    assert auth.verify_password("anything", "scrypt$not-hex$not-hex") is False


def test_validate_password_strength_enforces_policy() -> None:
    assert auth.validate_password_strength("short")
    assert auth.validate_password_strength("alllowercase1!")
    assert auth.validate_password_strength("ALLUPPERCASE1!")
    assert auth.validate_password_strength("NoDigitsHere!!")
    assert auth.validate_password_strength("NoSpecial12345")
    assert auth.validate_password_strength("Has Space123!")
    assert auth.validate_password_strength("StrongPass#2026") == []


def test_generate_strong_password_and_write_admin_env(tmp_path: Path) -> None:
    generated = auth.generate_strong_password()
    assert auth.validate_password_strength(generated) == []
    assert all(passed for _, passed in auth.password_policy_checks(generated))

    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_HOST=localhost\nADMIN_USERNAME=old_admin\n", encoding="utf-8")
    pw_hash = auth.hash_password(generated)
    auth.write_admin_env("new_admin", generated, pw_hash, env_path=env_file)

    content = env_file.read_text(encoding="utf-8")
    assert "POSTGRES_HOST=localhost" in content
    assert "ADMIN_USERNAME=new_admin" in content
    assert "ADMIN_USERNAME=old_admin" not in content
    assert f"ADMIN_PASSWORD={generated}" in content
    assert f"ADMIN_PASSWORD_HASH={pw_hash}" in content


def test_verify_admin_credentials_with_hash_and_plain_fallback() -> None:
    hashed = auth.hash_password("demo-admin-pass")
    cfg_hash = SimpleNamespace(
        admin_username="admin", admin_password_hash=hashed, admin_password=""
    )
    assert auth.is_admin_auth_configured(cfg_hash) is True
    assert auth.verify_admin_credentials("admin", "demo-admin-pass", cfg_hash) is True
    assert auth.verify_admin_credentials(" admin ", "demo-admin-pass", cfg_hash) is True
    assert auth.verify_admin_credentials("other", "demo-admin-pass", cfg_hash) is False
    assert auth.verify_admin_credentials("admin", "wrong", cfg_hash) is False

    cfg_plain = SimpleNamespace(
        admin_username="ops", admin_password_hash="", admin_password="local-only-password"
    )
    assert auth.verify_admin_credentials("ops", "local-only-password", cfg_plain) is True
    assert auth.verify_admin_credentials("ops", "nope", cfg_plain) is False

    cfg_empty = SimpleNamespace(admin_username="admin", admin_password_hash="", admin_password="")
    assert auth.is_admin_auth_configured(cfg_empty) is False
    assert auth.verify_admin_credentials("admin", "", cfg_empty) is False


def test_data_management_blocks_unconfigured_admin(auth_env: pytest.MonkeyPatch) -> None:
    at = AppTest.from_file(str(PAGE), default_timeout=30).run()
    assert not at.exception
    text = "\n".join(m.value for m in at.markdown)
    warnings = "\n".join(w.value for w in at.warning)
    assert "Admin Sign In" in text
    assert "ADMIN_PASSWORD_HASH" in warnings
    assert "Run all pipelines" not in "\n".join(b.label for b in at.button)


def test_data_management_rejects_bad_password_and_accepts_valid_hash(
    auth_env: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    pw_hash = auth.hash_password("cerbi-secret-123")
    auth_env.setenv("ADMIN_PASSWORD_HASH", pw_hash)
    import cerbi.config

    importlib.reload(cerbi.config)

    # Prevent real DB/Kafka calls once sign-in succeeds.
    import pandas as pd

    from cerbi.cdc import monitor
    from cerbi.db import queries

    monkeypatch.setattr(monitor, "get_cdc_health_snapshot", lambda **kwargs: None)
    monkeypatch.setattr(queries, "get_pipeline_run_history", lambda **kwargs: pd.DataFrame())
    monkeypatch.setattr(queries, "get_table_freshness", lambda *args, **kwargs: None)
    monkeypatch.setattr(queries, "get_cdc_throughput", lambda **kwargs: pd.DataFrame())

    at = AppTest.from_file(str(PAGE), default_timeout=30).run()
    assert not at.exception
    assert not at.session_state.get(auth.ADMIN_SESSION_KEY)

    # Wrong password stays on login screen.
    at.text_input(key="admin_login_username").set_value("admin")
    at.text_input(key="admin_login_password").set_value("wrong")
    at.button[0].click().run()
    assert not at.exception
    assert any("Invalid username or password." in e.value for e in at.error)
    assert not at.session_state.get(auth.ADMIN_SESSION_KEY)

    # Correct password signs in and shows Sign out in sidebar.
    at.text_input(key="admin_login_username").set_value("admin")
    at.text_input(key="admin_login_password").set_value("cerbi-secret-123")
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state[auth.ADMIN_SESSION_KEY] == "admin"
    assert any(b.label == "Sign out" for b in at.sidebar.button)
    assert "Admin Sign In" not in "\n".join(m.value for m in at.markdown)

    # Sign out clears the session and returns to login screen.
    next(b for b in at.sidebar.button if b.label == "Sign out").click().run()
    assert not at.exception
    assert not at.session_state.get(auth.ADMIN_SESSION_KEY)
    assert "Admin Sign In" in "\n".join(m.value for m in at.markdown)
