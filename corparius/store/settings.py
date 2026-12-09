"""The settings table the console writes and `config/store_layer` reads back."""

from __future__ import annotations

import time

from ..config.provider_table import LLM_API_KEYS
from .base import Connected, _locked


class SettingsMixin(Connected):
    # Settings saved from the console. Global, not per company: they are the
    # second layer of corparius/cfg.py, under the real process environment.
    @_locked
    def all_settings(self) -> dict[str, str]:
        from ..config import cfg, store_layer

        rows = self.db.execute("SELECT key, value FROM settings").fetchall()
        key = cfg.secret_key()
        return {r["key"]: store_layer.decode_setting(r["key"], r["value"], key) for r in rows}

    @_locked
    def get_setting(self, key) -> str | None:
        from ..config import cfg, store_layer

        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return store_layer.decode_setting(key, row["value"], cfg.secret_key()) if row else None

    @_locked
    def set_setting(self, key, value, secret: bool = False) -> None:
        from ..config import secretbox

        if key in LLM_API_KEYS:
            secret = True
            if value:
                from ..kernel import crypto

                value = crypto.encrypt(value, secretbox.require_external_key())
        elif secret:
            value = secretbox.encrypt(value)
        self.db.execute(
            "INSERT OR REPLACE INTO settings (key, value, secret, updated_at) VALUES (?,?,?,?)",
            (key, value, 1 if secret else 0, time.time()),
        )
        self.db.commit()

    @_locked
    def delete_setting(self, key) -> bool:
        cur = self.db.execute("DELETE FROM settings WHERE key=?", (key,))
        self.db.commit()
        return cur.rowcount > 0

    @_locked
    def secret_rows(self) -> list[dict]:
        """Every stored secret, with whether it is currently ciphertext.

        The count is the honest answer to "is encryption actually on here?" —
        turning it on only affects the next write, so a store can have the
        passphrase set and still hold plaintext keys.
        """
        from ..config import secretbox

        rows = self.db.execute("SELECT key, value, secret FROM settings").fetchall()
        from ..config.settings_spec import SECRETS

        out = []
        for row in rows:
            if not (row["secret"] or row["key"] in SECRETS):
                continue
            out.append(
                {
                    "key": row["key"],
                    "encrypted": secretbox.is_encrypted(row["value"] or ""),
                    "empty": not (row["value"] or ""),
                }
            )
        return out

    @_locked
    def rewrite_secrets(self, to_encrypted: bool) -> list[str]:
        """Bring every stored secret to ciphertext, or back to plaintext.

        Without this, `CORP_SECRET_KEY` only ever protected the *next* write:
        an operator who turned encryption on still had every existing key in
        the clear, and a backup still had to blank them. Which made the setting
        look like it did something it did not do yet.

        Returns the names it changed. Empty values are skipped — there is
        nothing to protect, and encrypting "" would only make it unreadable.
        """
        from ..config import secretbox

        rows = self.secret_rows.__wrapped__(self)  # already holding the lock
        provider_rows = [r for r in rows if not r["empty"] and r["key"] in LLM_API_KEYS]
        if provider_rows and not to_encrypted:
            raise secretbox.StorageRefused("LLM API keys cannot be converted to plaintext.")
        if provider_rows:
            secretbox.require_external_key()

        updates: list[tuple[str, float, str, str]] = []
        for row in rows:
            if row["empty"]:
                continue
            stored = self.db.execute(
                "SELECT value FROM settings WHERE key=?", (row["key"],)
            ).fetchone()["value"]
            if row["encrypted"] and to_encrypted:
                secretbox.decrypt(stored)
            if row["encrypted"] == to_encrypted:
                continue
            plain = secretbox.decrypt(stored) if secretbox.is_encrypted(stored) else stored
            value = secretbox.encrypt(plain) if to_encrypted else plain
            updates.append((value, time.time(), row["key"], stored))
        with self.db:
            updated = self.db.executemany(
                "UPDATE settings SET value=?, secret=1, updated_at=? WHERE key=? AND value=?",
                updates,
            )
            if updated.rowcount != len(updates):
                raise secretbox.StorageRefused("Settings changed during migration. Retry.")
        if to_encrypted:
            checkpoint = self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if checkpoint[0]:
                raise secretbox.StorageRefused(
                    "The settings are encrypted. Stop other Corparius processes and retry "
                    "to finish clearing the SQLite journal."
                )
        return [key for _, _, key, _ in updates]
