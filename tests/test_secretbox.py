"""Opt-in secrets-at-rest encryption. The default (no CORP_SECRET_KEY) must be
byte-identical to plaintext; with a key set, secret settings round-trip through
the store and the resolver transparently."""

import pytest

from corparius.config import cfg, secretbox
from corparius.store import Store

crypto = pytest.importorskip("cryptography")


def test_disabled_is_passthrough(monkeypatch):
    monkeypatch.delenv("CORP_SECRET_KEY", raising=False)
    cfg.invalidate()
    assert secretbox.enabled() is False
    assert secretbox.encrypt("sk-123") == "sk-123"  # no-op when off
    assert secretbox.decrypt("sk-123") == "sk-123"


def test_roundtrip_when_enabled(monkeypatch):
    monkeypatch.setenv("CORP_SECRET_KEY", "correct horse battery staple")
    cfg.invalidate()
    token = secretbox.encrypt("sk-secret-value")
    assert token.startswith(secretbox.PREFIX)
    assert "sk-secret-value" not in token  # actually hidden
    assert secretbox.decrypt(token) == "sk-secret-value"
    assert secretbox.is_encrypted(token)


def test_decrypt_safe_never_raises_on_wrong_key(monkeypatch):
    monkeypatch.setenv("CORP_SECRET_KEY", "key-A")
    cfg.invalidate()
    token = secretbox.encrypt("value")
    monkeypatch.setenv("CORP_SECRET_KEY", "key-B")  # wrong key now
    cfg.invalidate()
    assert secretbox.decrypt_safe(token) == token  # returns as-is, no crash


def test_store_encrypts_secret_values_at_rest(monkeypatch, tmp_path):
    monkeypatch.setenv("CORP_SECRET_KEY", "a strong passphrase")
    monkeypatch.setenv("CORP_DATA_PATH", str(tmp_path / "data"))
    cfg.invalidate()
    store = Store(str(tmp_path / "data"))
    store.set_setting("ANTHROPIC_API_KEY", "sk-live-xyz", secret=True)
    store.set_setting("CORP_UI_HOST", "127.0.0.1", secret=False)

    # Raw column: the secret is ciphertext, the non-secret is plaintext.
    raw = {
        r["key"]: r["value"] for r in store.db.execute("SELECT key, value FROM settings").fetchall()
    }
    assert raw["ANTHROPIC_API_KEY"].startswith(secretbox.PREFIX)
    assert "sk-live-xyz" not in raw["ANTHROPIC_API_KEY"]
    assert raw["CORP_UI_HOST"] == "127.0.0.1"

    # Reading through the store and the resolver returns plaintext.
    assert store.get_setting("ANTHROPIC_API_KEY") == "sk-live-xyz"
    assert cfg.get("ANTHROPIC_API_KEY") == "sk-live-xyz"


def test_provider_keys_refused_without_external_key(monkeypatch, tmp_path):
    monkeypatch.delenv("CORP_SECRET_KEY", raising=False)
    monkeypatch.delenv("CORP_SECRET_KEY_FILE", raising=False)
    monkeypatch.setenv("CORP_DATA_PATH", str(tmp_path / "data"))
    with Store(str(tmp_path / "data")) as store:
        with pytest.raises(secretbox.StorageRefused, match="outside"):
            store.set_setting("ANTHROPIC_API_KEY", "synthetic-credential")
        assert store.secret_rows() == []


def test_provider_keys_refused_without_cryptography(monkeypatch, tmp_path):
    monkeypatch.setenv("CORP_SECRET_KEY", "synthetic master key")
    monkeypatch.setattr(secretbox, "available", lambda: False)
    with Store(str(tmp_path / "data")) as store:
        with pytest.raises(secretbox.StorageRefused, match="corparius\\[secrets\\]"):
            store.set_setting("GROQ_API_KEY", "synthetic-credential")
        assert store.secret_rows() == []


def test_key_file_must_be_outside_data_and_wrong_key_never_reaches_provider(monkeypatch, tmp_path):
    data = tmp_path / "data"
    monkeypatch.delenv("CORP_SECRET_KEY", raising=False)
    monkeypatch.setenv("CORP_DATA_PATH", str(data))
    with Store(str(data)) as store:
        unsafe = data / "master"
        unsafe.write_text("test-only", encoding="utf-8")
        monkeypatch.setenv("CORP_SECRET_KEY_FILE", str(unsafe))
        with pytest.raises(secretbox.StorageRefused):
            store.set_setting("OPENAI_API_KEY", "synthetic-credential")
        mount = tmp_path / "master"
        mount.write_text("fixture master key\n", encoding="utf-8")
        monkeypatch.setenv("CORP_SECRET_KEY_FILE", str(mount))
        store.set_setting("OPENAI_API_KEY", "synthetic-credential")
        assert store.secret_rows() == [{"key": "OPENAI_API_KEY", "encrypted": True, "empty": False}]
        assert cfg.get("OPENAI_API_KEY") == "synthetic-credential"
        monkeypatch.setenv("CORP_SECRET_KEY_FILE", str(tmp_path / "missing"))
        assert cfg.get("OPENAI_API_KEY") == ""
        assert store.get_setting("OPENAI_API_KEY") == ""
        monkeypatch.setenv("CORP_SECRET_KEY_FILE", str(mount))
        assert cfg.get("OPENAI_API_KEY") == "synthetic-credential"


def test_migration_with_the_wrong_key_keeps_legacy_data_for_retry(monkeypatch, tmp_path):
    with Store(str(tmp_path / "data")) as store:
        monkeypatch.setenv("CORP_SECRET_KEY", "initial test master")
        store.set_setting("GROQ_API_KEY", "protected")
        store.db.execute(
            "INSERT INTO settings (key, value, secret, updated_at) VALUES (?, ?, 1, 0)",
            ("ANTHROPIC_API_KEY", "old cleartext"),
        )
        store.db.commit()
        monkeypatch.setenv("CORP_SECRET_KEY", "wrong test master")
        with pytest.raises(RuntimeError, match="could not decrypt"):
            store.rewrite_secrets(to_encrypted=True)
        assert not {row["key"]: row["encrypted"] for row in store.secret_rows()}[
            "ANTHROPIC_API_KEY"
        ]
        monkeypatch.setenv("CORP_SECRET_KEY", "initial test master")
        assert store.rewrite_secrets(to_encrypted=True) == ["ANTHROPIC_API_KEY"]
        assert store.get_setting("ANTHROPIC_API_KEY") == "old cleartext"
