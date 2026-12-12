"""AT-SPI side: find the focused window's accessible frame and collect hint candidates.

Coordinates are always requested as Atspi.CoordType.WINDOW (relative to the
toplevel), because on Wayland apps can't know their own screen position.

All requests go through `a11y.fetch()` (raw D-Bus, pipelined), one batch per
tree level; libatspi is only used for its enums.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from gi.repository import GLib

from . import a11y
from .a11y import ACC, ACTION, COLLECTION, COMPONENT, Atspi, Node, Request, prop_request, request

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
_APP_PROPS = {"name": (ACC, "Name"), "windows": (ACC, "ChildCount"),
              "toolkit": (a11y.APPLICATION, "ToolkitName")}


def _app_info(apps: list[Node], props=("name", "windows")) -> list[dict]:
    """pid plus the given properties (keys of _APP_PROPS) of each app.

    Our own process is never asked: it can't answer while it is busy here, so
    each request would wait for the D-Bus timeout (GTK registers the daemon
    once it has shown an overlay, unless GTK_A11Y=none)."""
    pids = a11y.fetch([
        request(_BUS_DAEMON, "org.freedesktop.DBus", "GetConnectionUnixProcessID",
                GLib.Variant("(s)", (a.bus_name,)))
        for a in apps])
    out = [{"node": a, "pid": pid, "name": "", "windows": 0, "toolkit": ""}
           for a, pid in zip(apps, pids) if pid != os.getpid()]
    values = iter(a11y.fetch([prop_request(info["node"], *_APP_PROPS[p])
                              for info in out for p in props]))
    for info in out:
        for p in props:
            info[p] = next(values) or info[p]
    return out


def list_apps() -> list[dict]:
    return _app_info(a11y.desktop_apps(), ("name", "windows", "toolkit"))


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
    answers = a11y.fetch([r for f in frames
                          for r in (prop_request(f, ACC, "Name"), request(f, ACC, "GetState"))])
    names = [n or "" for n in answers[0::2]]
    states = [a11y.state_bits(s) if s else 0 for s in answers[1::2]]
    for f, name in zip(frames, names):  # 1) exact title match
        if title and name == title:
            return f
    for state in (S.ACTIVE, S.SHOWING):  # 2) ACTIVE, 3) first showing
        for f, st in zip(frames, states):
            if a11y.has(st, state):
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

@dataclass
class _Maybe:
    """A node whose state and role make it a possible candidate; details() decides."""
    key: tuple  # position in document order (results are sorted by it)
    node: Node
    role: int | None
    editable: bool
    focusable: bool
    depth: int
    in_web: bool


def _maybe(key, node, states: int, role, depth: int, in_web: bool) -> _Maybe | None:
    if role in _SKIP_ROLES:
        return None
    editable = a11y.has(states, S.EDITABLE)
    focusable = a11y.has(states, S.FOCUSABLE)
    if not (role in _ACTION_ROLE_INTS or editable or focusable):
        return None
    return _Maybe(key, node, role, editable, focusable, depth, in_web)


def _details(maybes: list[_Maybe], stats: Stats) -> list[Candidate]:
    """Fetch extents, name and actions of the possible candidates (two rounds:
    action names need the action count first), filter, then de-duplicate in
    document order."""
    first = a11y.fetch([r for m in maybes for r in (
        request(m.node, COMPONENT, "GetExtents", _WINDOW_COORDS),
        prop_request(m.node, ACC, "Name"),
        prop_request(m.node, ACTION, "NActions"),
    )])
    exts, names, counts = first[0::3], first[1::3], first[2::3]
    action_names = iter(a11y.fetch([
        request(m.node, ACTION, "GetName", GLib.Variant("(i)", (i,)))
        for m, n in zip(maybes, counts) for i in range(n or 0)]))

    found: list[tuple[tuple, Candidate]] = []
    for m, ext, name, n in zip(maybes, exts, names, counts):
        acts = [next(action_names) or "" for _ in range(n or 0)]
        if not (m.role in _ACTION_ROLE_INTS or m.editable or acts):
            continue
        if not ext or ext[2] <= 0 or ext[3] <= 0:
            continue  # clipping to the window happens after calibration
        role_name = a11y.role_name(m.role)
        if _is_noise(role_name, acts):
            stats.dropped_noise += 1
            continue
        x, y, w, h = ext
        found.append((m.key, Candidate(
            role=role_name, name=(name or "").strip(), x=x, y=y, w=w, h=h,
            actions=acts, editable=m.editable, focusable=m.focusable,
            depth=m.depth, in_web=m.in_web, node=m.node,
        )))

    cands: list[Candidate] = []
    seen_rects: dict[tuple[int, int, int, int], int] = {}  # rect -> index
    for _key, cand in sorted(found, key=lambda kc: kc[0]):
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


def _doc_extents(docs: list[tuple[tuple, Node]]) -> list:
    """WINDOW extents of document-web nodes, in document order."""
    docs = sorted(docs, key=lambda kd: kd[0])
    exts = a11y.fetch([request(n, COMPONENT, "GetExtents", _WINDOW_COORDS) for _k, n in docs])
    return [tuple(e) for e in exts if e]


def collect(
    frame: Node,
    bounds: tuple[int, int] | None = None,
    max_nodes: int = 8000,
    max_depth: int = 80,
) -> tuple[list[Candidate], Stats]:
    """Walk the frame's subtree one level at a time, pruning hidden subtrees
    (works everywhere). Each level is one fetch() of state, role and children
    for all its nodes; candidates' details are fetched once at the end."""
    t0 = time.monotonic()
    stats = Stats(method="walk")
    maybes: list[_Maybe] = []
    docs: list[tuple[tuple, Node]] = []
    level = [(frame, 0, False, ())]  # (node, depth, in_web, key)
    started = 0

    while level:
        if started + len(level) > max_nodes:
            level = level[:max_nodes - started]
            stats.capped = True
        started += len(level)
        answers = a11y.fetch([request(n, ACC, m) for n, *_ in level
                              for m in ("GetState", "GetRole", "GetChildren")])
        nxt = []
        for (node, depth, in_web, key), st, role, children in zip(
                level, answers[0::3], answers[1::3], answers[2::3]):
            stats.visited += 1
            if st is None:
                continue
            states = a11y.state_bits(st)
            if depth > 0 and not a11y.has(states, S.SHOWING):
                stats.pruned_hidden += 1
                continue
            if role == int(R.DOCUMENT_WEB):
                docs.append((key, node))
                in_web = True
            if depth > 0 and (m := _maybe(key, node, states, role, depth, in_web)):
                maybes.append(m)
            if depth >= max_depth:
                continue
            if children is None:  # no GetChildren (or manages descendants): one by one
                kids = node.children()
            else:
                kids = [Node.ref(c) for c in children]
            nxt.extend((child, depth + 1, in_web, key + (i,))
                       for i, child in enumerate(kids) if child is not None)
        level = nxt

    cands = _details(maybes, stats)
    stats.docs = _doc_extents(docs)
    stats.seconds = time.monotonic() - t0
    return cands, stats


def _bitset(values, words: int) -> list[int]:
    out = [0] * words
    for v in values:
        if int(v) < 32 * words:  # the wire format has no room for newer roles
            out[int(v) // 32] |= 1 << (int(v) % 32)
    return [w - (1 << 32) if w >= 1 << 31 else w for w in out]  # D-Bus `ai` is signed


def _matches(frame: Node, states: list, roles: list | None = None) -> Request:
    """A Collection.GetMatches request for SHOWING-style rules."""
    M = Atspi.CollectionMatchType
    rule = GLib.Variant("(aiia{ss}iaiiasib)", (
        _bitset(states, 2), int(M.ALL),
        {}, int(M.ALL),
        _bitset(roles or [], 4), int(M.ANY if roles else M.ALL),
        [], int(M.ALL),
        False,
    ))
    args = GLib.Variant.new_tuple(
        rule,
        GLib.Variant("u", int(Atspi.CollectionSortOrder.CANONICAL)),
        GLib.Variant("i", 0),
        GLib.Variant("b", True),
    )
    return request(frame, COLLECTION, "GetMatches", args)


def collect_collection(frame: Node, web_scaled: bool) -> tuple[list[Candidate], Stats] | None:
    """Ask the app for matching nodes in a few D-Bus calls (AT-SPI Collection).

    Returns None if the app doesn't implement Collection (e.g. GTK4). The tree
    structure is lost, so `in_web` can't be known per node: for Chromium apps
    (web_scaled=True) every node is treated as web content. Native Chromium
    widgets (e.g. Electron window controls) may then be misplaced.
    """
    t0 = time.monotonic()
    stats = Stats(method="collection")
    doc_refs, *queries = a11y.fetch([
        _matches(frame, [S.SHOWING], [R.DOCUMENT_WEB]),
        _matches(frame, [S.SHOWING], sorted(ACTION_ROLES, key=int)),
        _matches(frame, [S.SHOWING, S.FOCUSABLE]),
        _matches(frame, [S.SHOWING, S.EDITABLE]),
    ])
    if doc_refs is None and all(q is None for q in queries):
        return None

    nodes: list[Node] = []  # in query order, each node once
    seen: set[Node] = set()
    for refs in queries:
        for node in (Node.ref(r) for r in refs or []):
            if node is not None and node not in seen:
                seen.add(node)
                nodes.append(node)
    stats.visited = len(nodes)
    answers = a11y.fetch([request(n, ACC, m) for n in nodes for m in ("GetState", "GetRole")])
    maybes = [m for i, (node, st, role) in enumerate(zip(nodes, answers[0::2], answers[1::2]))
              if st is not None
              and (m := _maybe((i,), node, a11y.state_bits(st), role, -1, web_scaled))]

    cands = _details(maybes, stats)
    docs = [Node.ref(r) for r in doc_refs or []]
    stats.docs = _doc_extents([((i,), n) for i, n in enumerate(docs) if n is not None])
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
