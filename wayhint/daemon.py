"""`wayhint daemon`: keep Python, GTK and the AT-SPI connection warm.

`wayhint pick` sends a request over the Unix socket in client.socket_path(); the
daemon scans the focused window, shows the overlay, acts on the choice, and
replies with the exit code and any -v log. Triggering pick while an overlay is
open closes it (so the same key toggles).
"""

from __future__ import annotations

import json
import os
import socket
import sys
import traceback

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from . import a11y, overlay, picker  # noqa: E402
from .client import socket_path  # noqa: E402
from .scan import ScanError  # noqa: E402


def _reply(conn: socket.socket, code: int, log: list[str] | None = None) -> None:
    try:
        conn.sendall(json.dumps({"exit": code, "log": log or []}).encode())
    except OSError:
        pass  # client went away (e.g. killed); nothing to do
    finally:
        conn.close()


class Daemon:
    def __init__(self) -> None:
        self.app = Gtk.Application()
        self.app.connect("activate", self._on_activate)
        self.sock: socket.socket | None = None
        self.current: overlay.Overlay | None = None
        self.path = socket_path()

    def run(self) -> int:
        try:
            return self.app.run([])
        finally:
            if self.sock is not None:
                self.sock.close()
                try:
                    os.unlink(self.path)
                except FileNotFoundError:
                    pass

    # --- setup -----------------------------------------------------------------

    def _on_activate(self, app) -> None:
        if not self._listen():
            return
        app.hold()  # no windows most of the time; keep running anyway
        a11y.bus()  # open the accessibility bus connection now, not on the first pick
        print(f"wayhint daemon: listening on {self.path}", file=sys.stderr)

    def _listen(self) -> bool:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        if os.path.exists(self.path):
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.connect(self.path)
                print("wayhint daemon: already running", file=sys.stderr)
                probe.close()
                return False
            except OSError:
                os.unlink(self.path)  # stale socket from a crashed daemon
            finally:
                probe.close()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        os.chmod(self.path, 0o600)
        self.sock.listen(8)
        self.sock.setblocking(False)
        GLib.io_add_watch(self.sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN,
                          self._on_accept)
        return True

    # --- requests --------------------------------------------------------------

    def _on_accept(self, _fd, _cond) -> bool:
        try:
            conn, _ = self.sock.accept()
        except BlockingIOError:
            return True
        conn.setblocking(True)
        conn.settimeout(2)
        try:
            line = conn.makefile("rb").readline()
            req = json.loads(line)
        except (OSError, ValueError) as e:
            _reply(conn, 2, [f"wayhint daemon: bad request: {e}"])
            return True
        conn.settimeout(None)

        cmd = req.get("cmd")
        if cmd == "ping":
            _reply(conn, 0, ["pong"])
        elif cmd == "quit":
            if self.current:
                self.current.cancel()
            _reply(conn, 0)
            self.app.quit()
        elif cmd == "pick":
            if self.current is not None:
                # Same key again while the overlay is open: close it.
                self.current.cancel()
                _reply(conn, 130)
            else:
                self._pick(conn, picker.Options.from_dict(req.get("args") or {}))
        else:
            _reply(conn, 2, [f"wayhint daemon: unknown command {cmd!r}"])
        return True

    def _pick(self, conn: socket.socket, opts: picker.Options) -> None:
        try:
            p = picker.prepare(opts)
        except ScanError as e:
            _reply(conn, 2, [f"wayhint: {e}"])
            return
        except Exception:
            _reply(conn, 2, traceback.format_exc().splitlines())
            return
        if not p.boxes:
            _reply(conn, 1, p.log + ["wayhint: nothing to hint in this window"])
            return

        def done(choice) -> None:
            self.current = None
            if choice is None:
                _reply(conn, 130, p.log)
                return

            def act_now() -> bool:
                try:
                    picker.apply(p, choice, opts)
                    _reply(conn, 0, p.log)
                except Exception:
                    _reply(conn, 2, p.log + traceback.format_exc().splitlines())
                return False

            # Let the overlay unmap and keyboard focus return to the app first.
            GLib.timeout_add(50, act_now)

        self.current = overlay.Overlay(self.app, p.scan.out.name, p.boxes, done,
                                       alphabet=opts.alphabet, show_boxes=opts.boxes)


def main() -> int:
    return Daemon().run()
