"""Talk to a running `wayhint daemon` over a Unix socket.

Deliberately imports nothing from GObject/GTK, so `wayhint pick` with a daemon
running starts in plain-Python time.

Protocol: the client sends one JSON line {"cmd": ..., "args": {...}}, the daemon
answers with one JSON object {"exit": int, "log": [lines]} and closes.
"""

from __future__ import annotations

import json
import os
import socket


def socket_path() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/wayhint-{os.getuid()}"
    return os.path.join(runtime, "wayhint.sock")


def request(cmd: str, args: dict | None = None) -> dict | None:
    """Send a request; None if no daemon is listening. Blocks until the daemon
    answers (for `pick` that is after the user chose or cancelled)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(socket_path())
    except (FileNotFoundError, ConnectionRefusedError):
        s.close()
        return None
    with s:
        s.sendall(json.dumps({"cmd": cmd, "args": args or {}}).encode() + b"\n")
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    try:
        return json.loads(data or b"{}")
    except json.JSONDecodeError:
        return {"exit": 2, "log": ["wayhint: bad reply from daemon"]}
