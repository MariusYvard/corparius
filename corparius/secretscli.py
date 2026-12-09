"""Manage encryption of settings already saved in Corparius."""

from __future__ import annotations

import sys
from typing import NoReturn

from .config import cfg, secretbox
from .kernel import dotenv, paths


def _fail(msg: str) -> NoReturn:
    sys.exit(f"error: {msg}")


def _store():
    from .app.support import open_store

    return open_store()


def cmd_status(args) -> None:
    with _store() as store:
        held = [row for row in store.secret_rows() if not row["empty"]]
    encrypted = sum(row["encrypted"] for row in held)
    print(f"cryptography installed: {'yes' if secretbox.available() else 'no'}")
    print(f"master key supplied externally: {'yes' if cfg.external_secret_key() else 'no'}")
    print(f"secrets stored: {len(held)}  encrypted: {encrypted}")
    for row in sorted(held, key=lambda row: row["key"]):
        print(f"  {'encrypted' if row['encrypted'] else 'PLAINTEXT':<10} {row['key']}")
    if len(held) != encrypted:
        print("Supply the master key externally, then run 'corparius secrets on'.")


def cmd_on(args) -> None:
    try:
        secretbox.require_external_key()
        with _store() as store:
            changed = store.rewrite_secrets(to_encrypted=True)
    except (secretbox.StorageRefused, RuntimeError) as exc:
        _fail(str(exc))
    env_file = paths.dotenv_file()
    if env_file.is_file():
        dotenv.merge_into(env_file, {"CORP_SECRET_KEY": ""})
    cfg.invalidate()
    print(f"{len(changed)} stored secret(s) encrypted. Keep the master key in your secret manager.")


def cmd_off(args) -> None:
    """Retain the command for non-LLM secrets with legacy opt-in encryption."""
    if cfg.external_secret_key():
        _fail("Remove the externally managed master key only after securing its encrypted data.")
    if not secretbox.enabled():
        print("No legacy encryption key is configured.")
        return
    try:
        with _store() as store:
            changed = store.rewrite_secrets(to_encrypted=False)
    except (secretbox.StorageRefused, RuntimeError) as exc:
        _fail(str(exc))
    dotenv.merge_into(paths.dotenv_file(), {"CORP_SECRET_KEY": ""})
    cfg.invalidate()
    print(f"{len(changed)} legacy non-LLM secret(s) written back in plaintext.")


def add_parser(sub) -> None:
    command = sub.add_parser("secrets", help="manage encrypted settings")
    actions = command.add_subparsers(dest="secrets_cmd", required=True)
    actions.add_parser("status", help="report storage status").set_defaults(fn=cmd_status)
    actions.add_parser("on", help="migrate settings with an external key").set_defaults(fn=cmd_on)
    actions.add_parser("off", help="disable legacy non-LLM encryption").set_defaults(fn=cmd_off)
