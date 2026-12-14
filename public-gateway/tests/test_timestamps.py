"""Configured timestamps carry their offset into persisted records."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import asyncssh

import audit_log
import settings
import storage
import timestamps


def test_configured_timezone_is_used_in_new_records(monkeypatch, audit_file):
    monkeypatch.setattr(settings, "TIMEZONE", ZoneInfo("Europe/Istanbul"))
    stamp = timestamps.now()
    parsed = datetime.fromisoformat(stamp)
    assert parsed.utcoffset() == timedelta(hours=3)

    audit_log.record("web", "timezone_check")
    assert datetime.fromisoformat(audit_file()[0]["at"]).utcoffset() == timedelta(hours=3)

    key = asyncssh.generate_private_key("ssh-ed25519")
    entry = storage.shared_key_entry("test", key)
    assert datetime.fromisoformat(entry["created"]).utcoffset() == timedelta(hours=3)
