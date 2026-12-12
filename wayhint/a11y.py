"""Minimal AT-SPI client over raw D-Bus (Gio), with pipelined requests.

Why not libatspi: every libatspi call is one blocking D-Bus round trip, and
apps answer on their main thread. Firefox takes ~85 µs per request, but a
round trip costs several times that, so a walk spends most of its time
waiting. Here a `Batch` keeps many requests in flight at once, so the walk is
limited by how fast the app answers, not by latency (~2.5x faster on Firefox).

It also sidesteps libatspi's object cache: every pick reads fresh data, which
the long-lived daemon needs (the cache would otherwise answer with states,
names and children from an earlier pick).

Only the Atspi enums are used from libatspi; it never opens its own connection.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio, GLib  # noqa: E402

ACC = "org.a11y.atspi.Accessible"
COMPONENT = "org.a11y.atspi.Component"
ACTION = "org.a11y.atspi.Action"
APPLICATION = "org.a11y.atspi.Application"
COLLECTION = "org.a11y.atspi.Collection"
PROPS = "org.freedesktop.DBus.Properties"
REGISTRY = "org.a11y.atspi.Registry"
ROOT = "/org/a11y/atspi/accessible/root"
NULL_PATH = "/org/a11y/atspi/null"

SYNC_TIMEOUT_MS = 1000
ASYNC_TIMEOUT_MS = 2000

_bus: Gio.DBusConnection | None = None


def bus() -> Gio.DBusConnection:
    """The accessibility bus (its address comes from org.a11y.Bus on the session bus)."""
    global _bus
    if _bus is None or _bus.is_closed():
        session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        addr = session.call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None,
            GLib.VariantType("(s)"), Gio.DBusCallFlags.NONE, SYNC_TIMEOUT_MS, None,
        ).unpack()[0]
        _bus = Gio.DBusConnection.new_for_address_sync(
            addr,
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None,
        )
    return _bus


def state_bits(words) -> int:
    """GetState's `au` as one int; test with `bits & (1 << int(StateType.X))`."""
    bits = 0
    for i, w in enumerate(words):
        bits |= int(w) << (32 * i)
    return bits


def has(bits: int, state) -> bool:
    return bool(bits & (1 << int(state)))


def role_name(role: int | None) -> str:
    if role is None:
        return "?"
    try:
        return Atspi.role_get_name(Atspi.Role(role)) or "?"
    except Exception:
        return "?"


class Node:
    """An accessible object: (bus name, object path). Methods are blocking calls
    that return a default instead of raising (dead objects, missing interfaces)."""

    __slots__ = ("bus_name", "path")

    def __init__(self, bus_name: str, path: str):
        self.bus_name = bus_name
        self.path = path

    @classmethod
    def ref(cls, ref) -> Node | None:
        bn, path = ref
        if not bn or path == NULL_PATH:
            return None
        return cls(bn, path)

    def __eq__(self, other):
        return isinstance(other, Node) and (self.bus_name, self.path) == (
            other.bus_name, other.path)

    def __hash__(self):
        return hash((self.bus_name, self.path))

    def __repr__(self):
        return f"Node({self.bus_name} {self.path})"

    def call(self, iface: str, method: str, args=None, default=None):
        try:
            return bus().call_sync(self.bus_name, self.path, iface, method, args, None,
                                   Gio.DBusCallFlags.NONE, SYNC_TIMEOUT_MS, None).unpack()
        except GLib.Error:
            return default

    def prop(self, iface: str, name: str, default=None):
        r = self.call(PROPS, "Get", GLib.Variant("(ss)", (iface, name)))
        return default if r is None else r[0]

    # --- Accessible ---
    def name(self) -> str:
        return self.prop(ACC, "Name", "") or ""

    def role(self) -> int | None:
        r = self.call(ACC, "GetRole")
        return None if r is None else r[0]

    def role_name(self) -> str:
        return role_name(self.role())

    def states(self) -> int | None:
        r = self.call(ACC, "GetState")
        return None if r is None else state_bits(r[0])

    def child_count(self) -> int:
        return self.prop(ACC, "ChildCount", 0) or 0

    def children(self) -> list[Node]:
        r = self.call(ACC, "GetChildren")
        if r is None:  # not implemented (or manages descendants): one by one
            r = ([self.call(ACC, "GetChildAtIndex", GLib.Variant("(i)", (i,)), (None,))[0]
                  for i in range(self.child_count())],)
        return [n for n in (Node.ref(c) for c in r[0] if c) if n is not None]

    def parent(self) -> Node | None:
        r = self.prop(ACC, "Parent")
        return None if r is None else Node.ref(r)

    def attributes(self) -> dict:
        r = self.call(ACC, "GetAttributes")
        return {} if r is None else dict(r[0])

    def relation_set(self):
        return self.call(ACC, "GetRelationSet")

    # --- Application (call on the app's root node) ---
    def toolkit(self) -> str:
        return self.prop(APPLICATION, "ToolkitName", "") or ""

    def pid(self) -> int | None:
        r = _bus_daemon_call("GetConnectionUnixProcessID", self.bus_name)
        return None if r is None else r[0]

    # --- Component ---
    def extents(self) -> tuple[int, int, int, int] | None:
        r = self.call(COMPONENT, "GetExtents",
                      GLib.Variant("(u)", (int(Atspi.CoordType.WINDOW),)))
        return None if r is None else tuple(r[0])

    def grab_focus(self) -> bool:
        r = self.call(COMPONENT, "GrabFocus")
        return bool(r and r[0])

    # --- Action ---
    def actions(self) -> list[str]:
        n = self.prop(ACTION, "NActions", 0) or 0
        return [(self.call(ACTION, "GetName", GLib.Variant("(i)", (i,)), ("",))[0] or "")
                for i in range(n)]

    def do_action(self, i: int) -> bool:
        r = self.call(ACTION, "DoAction", GLib.Variant("(i)", (i,)))
        return bool(r and r[0])


def _bus_daemon_call(method: str, name: str):
    try:
        return bus().call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                               "org.freedesktop.DBus", method, GLib.Variant("(s)", (name,)),
                               None, Gio.DBusCallFlags.NONE, SYNC_TIMEOUT_MS, None).unpack()
    except GLib.Error:
        return None


def desktop_apps() -> list[Node]:
    r = Node(REGISTRY, ROOT).call(ACC, "GetChildren")
    return [n for n in (Node.ref(c) for c in (r[0] if r else [])) if n is not None]


class Batch:
    """Pipelined async calls. Queue calls with callbacks (which may queue more),
    then run() until everything has been answered.

    Replies are dispatched on a private main context, so a scan inside the
    daemon's main loop can't re-enter the daemon's other handlers.
    """

    def __init__(self, max_in_flight: int = 128):
        self.max_in_flight = max_in_flight
        self.ctx = GLib.MainContext()
        self.queue: deque = deque()
        self.in_flight = 0
        self.conn = bus()

    def call(self, node: Node, iface: str, method: str, args,
             cb: Callable[[tuple | None], None]) -> None:
        """cb gets the unpacked reply tuple, or None on any error."""
        self.queue.append((node, iface, method, args, cb))

    def prop(self, node: Node, iface: str, name: str, cb) -> None:
        self.call(node, PROPS, "Get", GLib.Variant("(ss)", (iface, name)),
                  lambda r: cb(None if r is None else r[0]))

    def _pump(self) -> None:
        # FIFO keeps requests roughly in tree order, so the app answers a level
        # before moving deeper.
        while self.queue and self.in_flight < self.max_in_flight:
            node, iface, method, args, cb = self.queue.popleft()
            self.in_flight += 1
            self.conn.call(node.bus_name, node.path, iface, method, args, None,
                           Gio.DBusCallFlags.NONE, ASYNC_TIMEOUT_MS, None,
                           self._done, cb)

    def _done(self, conn, res, cb) -> None:
        self.in_flight -= 1
        try:
            value = conn.call_finish(res).unpack()
        except GLib.Error:
            value = None
        cb(value)

    def run(self) -> None:
        self.ctx.push_thread_default()
        try:
            self._pump()
            while self.in_flight or self.queue:
                self.ctx.iteration(True)
                self._pump()
        finally:
            self.ctx.pop_thread_default()
