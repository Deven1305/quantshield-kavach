"""Add KAVACH's owner 2FA to your authenticator app, and check that it works.

    uv run python -m kavach.tools.owner_2fa

It opens a QR code made from TOTP_SECRET in .env. In Microsoft Authenticator, tap + > Other account > Scan a QR code.
It also prints the key, for typing in by hand. Then it asks for the 6-digit code your app shows for KAVACH and says
whether it matches, so you know resumes and approvals will work. The picture is deleted when you finish.

Run it yourself, on your own screen: it shows the secret on purpose.
"""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

import pyotp
import segno

from kavach.config import Settings
from kavach.gateway.approvals import verify_totp

TRIES = 3


def provisioning_uri(secret: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name="owner", issuer_name="KAVACH")


def grouped(secret: str) -> str:
    """The key in groups of four, easier to type on a phone."""
    return " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))


def write_qr(uri: str, path: Path) -> Path:
    segno.make(uri, error="m").save(str(path), scale=10, border=4)
    return path


def open_picture(path: Path) -> None:
    """Show the QR with the computer's picture viewer (Windows), or say where it is."""
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - a file this tool just wrote, opened with its default viewer
    else:
        print(f"Open this picture to scan it: {path}")


def main(
    argv: Sequence[str] | None = None,
    *,
    ask: Callable[[str], str] = input,
    show: Callable[[Path], None] = open_picture,
) -> int:
    del argv
    secret = Settings().totp_secret
    if secret is None:
        print("No TOTP_SECRET in .env yet: run uv run python -m kavach.tools.setup_env first.")
        return 1
    key = secret.get_secret_value()
    # ignore_cleanup_errors: on Windows a picture viewer may still hold the file when this returns
    with tempfile.TemporaryDirectory(prefix="kavach-2fa-", ignore_cleanup_errors=True) as folder:
        picture = write_qr(provisioning_uri(key), Path(folder) / "kavach-2fa.png")
        show(picture)
        print("A QR code is open on screen. In Microsoft Authenticator: + > Other account > Scan a QR code.")
        print("(Google Authenticator, 1Password and others scan it too.)")
        print(f"No camera? Choose 'enter code manually': account name KAVACH, key {grouped(key)}")
        print()
        matched = False
        for _ in range(TRIES):
            code = ask("Type the 6-digit code your app shows for KAVACH (or press Enter to stop): ").strip()
            if not code:
                break
            if verify_totp(key, code.replace(" ", "")):
                matched = True
                break
            print("That code does not match. Let the phone set its time automatically, wait for the next code,")
            print("or scan the QR again.")
        with contextlib.suppress(OSError):  # a viewer may still hold the file; the folder is removed anyway
            picture.unlink()
    if matched:
        print("It matches: your app now approves KAVACH's resumes, close-alls and new lanes. Close the picture window.")
        return 0
    print("Not confirmed yet. Run this again once the app shows a KAVACH code. Close the picture window.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
