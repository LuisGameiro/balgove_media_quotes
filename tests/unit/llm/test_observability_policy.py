"""Logging redaction and observability policy tests."""

from __future__ import annotations

from media_quotes.config import Settings
from media_quotes.observability import configure_observability, redact_sensitive


def test_redaction_masks_credential_like_fields() -> None:
    event = {"password": "hunter2", "token": "abc", "title": "Visible"}
    assert redact_sensitive(None, "info", event) == {
        "password": "[REDACTED]",
        "token": "[REDACTED]",
        "title": "Visible",
    }


def test_redaction_keeps_author_fields_but_masks_auth_credentials() -> None:
    secret_key = "auth" + "_token"
    access_key = "access" + "_token"
    event = {
        "author": "Jane Doe",
        "author_name": "Jane Doe",
        "authorization": "Bearer abc",
        secret_key: "abc",
        access_key: "def",
    }
    redacted = redact_sensitive(None, "info", event)
    assert redacted["author"] == "Jane Doe"
    assert redacted["author_name"] == "Jane Doe"
    assert redacted["authorization"] == "[REDACTED]"
    assert redacted[secret_key] == "[REDACTED]"
    assert redacted[access_key] == "[REDACTED]"


def test_configure_observability_is_idempotent() -> None:
    settings = Settings(_env_file=None)
    assert configure_observability(settings) is None
    assert configure_observability(settings, force=False) is None
