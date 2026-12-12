"""AT-SPI side: find the focused window's accessible frame and collect hint candidates.

Coordinates are always requested as Atspi.CoordType.WINDOW (relative to the
toplevel), because on Wayland apps can't know their own screen position.

All requests go through `a11y` (raw D-Bus, pipelined); libatspi is only used
for its enums.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from gi.repository import GLib

from . import a11y
from .a11y import ACC, ACTION, COLLECTION, COMPONENT, Atspi, Node

R = Atspi.Role
S = Atspi.StateType

ACTION_ROLES = {
    R.PUSH_BUTTON,
    R.TOGGLE_BUTTON,
    R.CHECK_BOX,
    R.RADIO_BUTTON,
    R.LINK,
    R.MENU_ITEM,
    R.CHECK_MENU_ITEM,
    R.RADIO_MENU_ITEM,
    R.PAGE_TAB,
    R.COMBO_BOX,
    R.LIST_ITEM,
    R.TREE_ITEM,
    R.SPIN_BUTTON,
    R.SLIDER,
    R.ENTRY,
    R.PASSWORD_TEXT,
}
for _name in ("PUSH_BUTTON_MENU",):  # newer at-spi versions only
    if hasattr(R, _name):
        ACTION_ROLES.add(getattr(R, _name))
_ACTION_ROLE_INTS = {int(r) for r in ACTION_ROLES}
_SKIP_ROLES = {int(R.FRAME), int(R.WINDOW), int(R.APPLICATION)}
_WINDOW_COORDS = GLib.Variant("(u)", (int(Atspi.CoordType.WINDOW),))


@dataclass
class Candidate:
    role: str
    name: str
    x: int
    y: int
    w: int
    h: int
    actions: list[str]
    editable: bool
    focusable: bool
    depth: int
    in_web: bool = False  # inside a Chromium/Firefox web document (may use physical px)
    node: Node | None = field(repr=False, compare=False, default=None)


@dataclass
class Stats:
    visited: int = 0
    pruned_hidden: int = 0
    capped: bool = False
    seconds: float = 0.0
    dropped_noise: int = 0
    method: str = "walk"
    # raw WINDOW extents of document-web nodes, in walk order (used for calibration)
    docs: list = field(default_factory=list)


NOISE_ROLES = {"landmark", "document web", "document frame", "panel", "section", "image",
               "scroll pane", "filler"}
WRAPPER_ACTIONS = {"clickAncestor", "showContextMenu"}


REAL_ACTIONS = {"press", "click", "jump", "activate", "open", "toggle", "select", "doDefault"}


def _score(actions: list[str], editable: bool) -> int:
    """Prefer, among elements with identical boxes, the one that actually does something."""
    if editable:
        return 3
    if any(a in REAL_ACTIONS for a in actions):
        return 2
    return 0 if "clickAncestor" in actions else 1


def _is_noise(role_name: str, actions: list[str]) -> bool:
    """Elements that are only 'clickable' because an ancestor is, or are big containers."""
    if role_name in ("landmark", "document web", "document frame"):
        return True
    return role_name in NOISE_ROLES and set(actions) <= WRAPPER_ACTIONS


# --- apps and windows ------------------------------------------------------------

_BUS_DAEMON = Node("org.freedesktop.DBus", "/org/freedesktop/DBus")


def _app_info(apps: list[Node], props=("Name", "ChildCount")) -> list[dict]:
    """pid plus the given Accessible properties of each app.

    Our own process is never asked: it can't answer while it is busy here, so
    each request would wait for the D-Bus timeout (GTK registers the daemon
    once it has shown an overlay, unless GTK_A11Y=none)."""
    out = [{"node": a, "pid": None, "name": "", "windows": 0, "toolkit": ""} for a in apps]
    b = a11y.Batch()
    for info in out:
        b.call(_BUS_DAEMON, "org.freedesktop.DBus", "GetConnectionUnixProcessID",
               GLib.Variant("(s)", (info["node"].bus_name,)),
               lambda r, info=info: info.__setitem__("pid", r[0] if r else None))
    b.run()

    out = [info for info in out if info["pid"] != os.getpid()]
    b = a11y.Batch()
    for info in out:
        a = info["node"]
        if "Name" in props:
            b.prop(a, ACC, "Name", lambda v, info=info: info.__setitem__("name", v or ""))
        if "ChildCount" in props:
            b.prop(a, ACC, "ChildCount",
                   lambda v, info=info: info.__setitem__("windows", v or 0))
        if "ToolkitName" in props:
            b.prop(a, a11y.APPLICATION, "ToolkitName",
                   lambda v, info=info: info.__setitem__("toolkit", v or ""))
    b.run()
    return out


def list_apps() -> list[dict]:
    return _app_info(a11y.desktop_apps(), ("Name", "ChildCount", "ToolkitName"))


def find_app(pid: int | None, app_id: str | None) -> Node | None:
    apps = _app_info(a11y.desktop_apps())
    # One process can register several apps (e.g. a GTK tray icon next to the Qt
    # main window); prefer the one that has windows.
    by_windows = sorted(apps, key=lambda a: a["windows"] == 0)
    if pid is not None:
        for a in by_windows:
            if a["pid"] == pid:
                return a["node"]
    if app_id:
        key = app_id.lower().split(".")[-1]
        for a in by_windows:
            if key and key in a["name"].lower():
                return a["node"]
    return None


def find_frame(app: Node, title: str) -> Node | None:
    frames = app.children()
    if not frames:
        return None
    info = [{"name": "", "states": 0} for _ in frames]
    b = a11y.Batch()
    for f, d in zip(frames, info):
        b.prop(f, ACC, "Name", lambda v, d=d: d.__setitem__("name", v or ""))
        b.call(f, ACC, "GetState", None,
               lambda r, d=d: d.__setitem__("states", a11y.state_bits(r[0]) if r else 0))
    b.run()
    for f, d in zip(frames, info):  # 1) exact title match
        if title and d["name"] == title:
            return f
    for state in (S.ACTIVE, S.SHOWING):  # 2) ACTIVE, 3) first showing
        for f, d in zip(frames, info):
            if a11y.has(d["states"], state):
                return f
    return frames[0]


def is_chromium(app: Node) -> bool:
    return app.toolkit().lower() == "chromium"


def wake_chromium(frame: Node) -> None:
    """Chromium builds its web accessibility tree lazily: it switches on when a client
    asks any of its objects for attributes or relations (as Orca does). No
    --force-renderer-accessibility needed, as long as the app registered with AT-SPI
    at startup (a11y bus IsEnabled / ACCESSIBILITY_ENABLED=1)."""
    frame.attributes()
    frame.relation_set()


def frame_extents(frame: Node):
    return frame.extents()


# --- candidates --------------------------------------------------------------------

class _Collector:
    """Shared candidate filtering for the tree walk and the Collection query.

    Requests are pipelined, so candidates complete in any order; each carries a
    key (its position in document order) and finish() sorts by it before
    de-duplicating, which keeps the result deterministic.
    """

    def __init__(self, stats: Stats, batch: a11y.Batch):
        self.stats = stats
        self.batch = batch
        self.found: list[tuple[tuple, Candidate]] = []

    def consider(self, node: Node, states: int, role: int | None, depth: int,
                 in_web: bool, key: tuple) -> None:
        if role in _SKIP_ROLES:
            return
        editable = a11y.has(states, S.EDITABLE)
        focusable = a11y.has(states, S.FOCUSABLE)
        action_role = role in _ACTION_ROLE_INTS
        if not (action_role or editable or focusable):
            return
        got: dict = {}

        def part(k):
            def cb(v):
                got[k] = v
                if len(got) == 3:
                    self._finish_one(node, role, got, editable, focusable, action_role,
                                     depth, in_web, key)
            return cb

        b = self.batch
        got_ext = part("ext")
        b.call(node, COMPONENT, "GetExtents", _WINDOW_COORDS,
               lambda r: got_ext(tuple(r[0]) if r else None))
        b.prop(node, ACC, "Name", part("name"))
        self._actions(node, part("acts"))

    def _actions(self, node: Node, cb) -> None:
        def got_n(n):
            if not n:
                cb([])
                return
            names: list = [None] * n
            left = [n]

            def one(i, r):
                names[i] = (r[0] if r else "") or ""
                left[0] -= 1
                if not left[0]:
                    cb(names)

            for i in range(n):
                self.batch.call(node, ACTION, "GetName", GLib.Variant("(i)", (i,)),
                                lambda r, i=i: one(i, r))

        self.batch.prop(node, ACTION, "NActions", got_n)

    def _finish_one(self, node, role, got, editable, focusable, action_role, depth,
                    in_web, key) -> None:
        acts = got["acts"]
        if not (action_role or editable or acts):
            return
        ext = got["ext"]
        if not ext or ext[2] <= 0 or ext[3] <= 0:
            return  # clipping to the window happens after calibration
        role_name = a11y.role_name(role)
        if _is_noise(role_name, acts):
            self.stats.dropped_noise += 1
            return
        x, y, w, h = ext
        self.found.append((key, Candidate(
            role=role_name,
            name=(got["name"] or "").strip(),
            x=x, y=y, w=w, h=h,
            actions=acts,
            editable=editable,
            focusable=focusable,
            depth=depth,
            in_web=in_web,
            node=node,
        )))

    def finish(self) -> list[Candidate]:
        cands: list[Candidate] = []
        seen_rects: dict[tuple[int, int, int, int], int] = {}  # rect -> index
        for _key, cand in sorted(self.found, key=lambda kc: kc[0]):
            rect = (cand.x, cand.y, cand.w, cand.h)
            idx = seen_rects.get(rect)
            if idx is None:
                seen_rects[rect] = len(cands)
                cands.append(cand)
            else:
                old = cands[idx]
                if _score(cand.actions, cand.editable) > _score(old.actions, old.editable):
                    if not cand.name:
                        cand.name = old.name
                    cands[idx] = cand
        return cands


def collect(
    frame: Node,
    bounds: tuple[int, int] | None = None,
    max_nodes: int = 8000,
    max_depth: int = 80,
) -> tuple[list[Candidate], Stats]:
    """Walk the frame's subtree, pruning hidden subtrees (works everywhere).

    Each node costs a few requests (state, role, children; extents, name and
    actions for candidates); they are all pipelined, level after level."""
    t0 = time.monotonic()
    stats = Stats(method="walk")
    batch = a11y.Batch()
    col = _Collector(stats, batch)
    docs: list[tuple[tuple, tuple]] = []
    started = [0]

    def visit(node: Node, depth: int, in_web: bool, key: tuple) -> None:
        if started[0] >= max_nodes:
            stats.capped = True
            return
        started[0] += 1
        got: dict = {}

        def part(k):
            def cb(v):
                got[k] = v
                if len(got) == 3:
                    process(node, depth, in_web, key, got)
            return cb

        batch.call(node, ACC, "GetState", None, part("st"))
        batch.call(node, ACC, "GetRole", None, part("role"))
        batch.call(node, ACC, "GetChildren", None, part("ch"))

    def process(node, depth, in_web, key, got) -> None:
        stats.visited += 1
        if got["st"] is None:
            return
        states = a11y.state_bits(got["st"][0])
        if depth > 0 and not a11y.has(states, S.SHOWING):
            stats.pruned_hidden += 1
            return
        role = got["role"][0] if got["role"] else None
        if role == int(R.DOCUMENT_WEB):
            batch.call(node, COMPONENT, "GetExtents", _WINDOW_COORDS,
                       lambda r: r and docs.append((key, tuple(r[0]))))
            in_web = True
        if depth > 0:
            col.consider(node, states, role, depth, in_web, key)
        if depth >= max_depth:
            return

        def descend(refs) -> None:
            for i, ref in enumerate(refs):
                child = Node.ref(ref) if ref else None
                if child is not None:
                    visit(child, depth + 1, in_web, key + (i,))

        if got["ch"] is not None:
            descend(got["ch"][0])
        else:  # no GetChildren (or the node manages descendants): one by one
            def got_count(n) -> None:
                refs: list = [None] * (n or 0)
                left = [len(refs)]

                def one(i, r):
                    refs[i] = r[0] if r else None
                    left[0] -= 1
                    if not left[0]:
                        descend(refs)

                for i in range(len(refs)):
                    batch.call(node, ACC, "GetChildAtIndex", GLib.Variant("(i)", (i,)),
                               lambda r, i=i: one(i, r))

            batch.prop(node, ACC, "ChildCount", got_count)

    visit(frame, 0, False, ())
    batch.run()
    stats.docs = [ext for _key, ext in sorted(docs, key=lambda kd: kd[0])]
    cands = col.finish()
    stats.seconds = time.monotonic() - t0
    return cands, stats


def _bitset(values, words: int) -> list[int]:
    out = [0] * words
    for v in values:
        if int(v) < 32 * words:  # the wire format has no room for newer roles
            out[int(v) // 32] |= 1 << (int(v) % 32)
    return [w - (1 << 32) if w >= 1 << 31 else w for w in out]  # D-Bus `ai` is signed


def _rule(states: list, roles: list | None = None) -> GLib.Variant:
    M = Atspi.CollectionMatchType
    return GLib.Variant("(aiia{ss}iaiiasib)", (
        _bitset(states, 2), int(M.ALL),
        {}, int(M.ALL),
        _bitset(roles or [], 4), int(M.ANY if roles else M.ALL),
        [], int(M.ALL),
        False,
    ))


def _get_matches(batch: a11y.Batch, frame: Node, rule: GLib.Variant, cb) -> None:
    args = GLib.Variant.new_tuple(
        rule,
        GLib.Variant("u", int(Atspi.CollectionSortOrder.CANONICAL)),
        GLib.Variant("i", 0),
        GLib.Variant("b", True),
    )
    batch.call(frame, COLLECTION, "GetMatches", args, cb)


def collect_collection(frame: Node, web_scaled: bool) -> tuple[list[Candidate], Stats] | None:
    """Ask the app for matching nodes in a few D-Bus calls (AT-SPI Collection).

    Returns None if the app doesn't implement Collection (e.g. GTK4). The tree
    structure is lost, so `in_web` can't be known per node: for Chromium apps
    (web_scaled=True) every node is treated as web content. Native Chromium
    widgets (e.g. Electron window controls) may then be misplaced.
    """
    t0 = time.monotonic()
    stats = Stats(method="collection")
    batch = a11y.Batch()
    queries = [
        _rule([S.SHOWING], [R.DOCUMENT_WEB]),
        _rule([S.SHOWING], sorted(ACTION_ROLES, key=int)),
        _rule([S.SHOWING, S.FOCUSABLE]),
        _rule([S.SHOWING, S.EDITABLE]),
    ]
    results: list = [None] * len(queries)
    for qi, q in enumerate(queries):
        _get_matches(batch, frame, q, lambda r, qi=qi: results.__setitem__(qi, r))
    batch.run()
    if all(r is None for r in results):
        return None

    batch = a11y.Batch()
    col = _Collector(stats, batch)
    docs: list[tuple[int, tuple]] = []
    for i, ref in enumerate(results[0][0] if results[0] else []):
        node = Node.ref(ref)
        if node is not None:
            batch.call(node, COMPONENT, "GetExtents", _WINDOW_COORDS,
                       lambda e, i=i: e and docs.append((i, tuple(e[0]))))

    seen: set[Node] = set()
    order = 0
    for r in results[1:]:
        for ref in (r[0] if r else []):
            node = Node.ref(ref)
            if node is None or node in seen:
                continue
            seen.add(node)
            stats.visited += 1
            order += 1
            got: dict = {}

            def part(k, node=node, key=(order,), got=got):
                def cb(v):
                    got[k] = v
                    if len(got) == 2 and got["st"] is not None:
                        col.consider(node, a11y.state_bits(got["st"][0]),
                                     got["role"][0] if got["role"] else None,
                                     -1, web_scaled, key)
                return cb

            batch.call(node, ACC, "GetState", None, part("st"))
            batch.call(node, ACC, "GetRole", None, part("role"))
    batch.run()
    stats.docs = [ext for _i, ext in sorted(docs)]
    cands = col.finish()
    stats.seconds = time.monotonic() - t0
    return cands, stats


def dump_tree(node: Node, max_depth: int, depth: int = 0, out=None):
    """Print the raw tree (for exploring what an app exposes)."""
    import sys

    out = out or sys.stdout
    if depth > max_depth:
        return
    states = node.states()
    flags = []
    if states is not None:
        for s, tag in ((S.SHOWING, "S"), (S.FOCUSABLE, "F"), (S.EDITABLE, "E"), (S.ACTIVE, "A")):
            if a11y.has(states, s):
                flags.append(tag)
    print(
        f"{'  ' * depth}{node.role_name()} "
        f"{node.name()[:50]!r} "
        f"[{''.join(flags)}] {node.extents()} {node.actions() or ''}",
        file=out,
    )
    for child in node.children():
        dump_tree(child, max_depth, depth + 1, out)
