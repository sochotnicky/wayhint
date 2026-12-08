"""AT-SPI side: find the focused window's accessible frame and collect hint candidates.

Coordinates are always requested as Atspi.CoordType.WINDOW (relative to the
toplevel), because on Wayland apps can't know their own screen position.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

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


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # dead objects, D-Bus timeouts, missing ifaces
        return default


def _extents(node) -> tuple[int, int, int, int] | None:
    comp = _safe(node.get_component_iface)
    if comp is None:
        return None
    r = _safe(lambda: comp.get_extents(Atspi.CoordType.WINDOW))
    if r is None:
        return None
    return (r.x, r.y, r.width, r.height)


def _actions(node) -> list[str]:
    act = _safe(node.get_action_iface)
    if act is None:
        return []
    n = _safe(act.get_n_actions, 0) or 0
    return [(_safe(lambda i=i: act.get_action_name(i), "") or "") for i in range(n)]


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
    node: object = field(repr=False, compare=False, default=None)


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


def list_apps():
    desktop = Atspi.get_desktop(0)
    out = []
    for i in range(_safe(desktop.get_child_count, 0) or 0):
        app = _safe(lambda i=i: desktop.get_child_at_index(i))
        if app is None:
            continue
        out.append(
            {
                "name": _safe(app.get_name, "") or "",
                "pid": _safe(app.get_process_id, -1),
                "toolkit": _safe(app.get_toolkit_name, "") or "",
                "windows": _safe(app.get_child_count, 0) or 0,
                "node": app,
            }
        )
    return out


def _uncached(app):
    """The daemon lives for hours: make sure libatspi doesn't answer from a cache
    filled during an earlier pick (states, names, children change all the time)."""
    _safe(lambda: app.set_cache_mask(Atspi.Cache.NONE))
    _safe(app.clear_cache)
    return app


def find_app(pid: int | None, app_id: str | None):
    apps = list_apps()
    if pid is not None:
        for a in apps:
            if a["pid"] == pid:
                return _uncached(a["node"])
    if app_id:
        key = app_id.lower().split(".")[-1]
        for a in apps:
            if key and key in a["name"].lower():
                return _uncached(a["node"])
    return None


def find_frame(app, title: str):
    frames = []
    for i in range(_safe(app.get_child_count, 0) or 0):
        f = _safe(lambda i=i: app.get_child_at_index(i))
        if f is not None:
            frames.append(f)
    if not frames:
        return None
    for f in frames:  # 1) exact title match
        if title and (_safe(f.get_name, "") or "") == title:
            return f
    for f in frames:  # 2) ACTIVE state
        st = _safe(f.get_state_set)
        if st is not None and st.contains(S.ACTIVE):
            return f
    for f in frames:  # 3) first showing
        st = _safe(f.get_state_set)
        if st is not None and st.contains(S.SHOWING):
            return f
    return frames[0]


def is_chromium(app) -> bool:
    return (_safe(app.get_toolkit_name, "") or "").lower() == "chromium"


def wake_chromium(frame) -> None:
    """Chromium builds its web accessibility tree lazily: it switches on when a client
    asks any of its objects for attributes or relations (as Orca does). No
    --force-renderer-accessibility needed, as long as the app registered with AT-SPI
    at startup (a11y bus IsEnabled / ACCESSIBILITY_ENABLED=1)."""
    _safe(frame.get_attributes)
    _safe(frame.get_relation_set)


def frame_extents(frame):
    return _extents(frame)


class _Collector:
    """Shared candidate filtering for the tree walk and the Collection query."""

    def __init__(self, stats: Stats):
        self.stats = stats
        self.cands: list[Candidate] = []
        self.seen_rects: dict[tuple[int, int, int, int], int] = {}  # rect -> index

    def consider(self, node, states, role, depth: int, in_web: bool) -> None:
        if role in (R.FRAME, R.WINDOW, R.APPLICATION):
            return
        editable = states.contains(S.EDITABLE)
        focusable = states.contains(S.FOCUSABLE)
        actions = None
        is_cand = role in ACTION_ROLES or editable
        if not is_cand and focusable:
            actions = _actions(node)
            is_cand = bool(actions)
        if not is_cand:
            return
        ext = _extents(node)
        if not ext or ext[2] <= 0 or ext[3] <= 0:
            return  # clipping to the window happens after calibration
        role_name = _safe(node.get_role_name, "?") or "?"
        acts = actions if actions is not None else _actions(node)
        if _is_noise(role_name, acts):
            self.stats.dropped_noise += 1
            return
        x, y, w, h = ext
        cand = Candidate(
            role=role_name,
            name=(_safe(node.get_name, "") or "").strip(),
            x=x, y=y, w=w, h=h,
            actions=acts,
            editable=editable,
            focusable=focusable,
            depth=depth,
            in_web=in_web,
            node=node,
        )
        idx = self.seen_rects.get(ext)
        if idx is None:
            self.seen_rects[ext] = len(self.cands)
            self.cands.append(cand)
        else:
            old = self.cands[idx]
            if _score(acts, editable) > _score(old.actions, old.editable):
                if not cand.name:
                    cand.name = old.name
                self.cands[idx] = cand


def collect(
    frame,
    bounds: tuple[int, int] | None = None,
    max_nodes: int = 8000,
    max_depth: int = 80,
) -> tuple[list[Candidate], Stats]:
    """Walk the frame's subtree node by node (works everywhere, slowest)."""
    t0 = time.monotonic()
    stats = Stats(method="walk")
    col = _Collector(stats)
    stack = [(frame, 0, False)]

    while stack:
        node, depth, in_web = stack.pop()
        stats.visited += 1
        if stats.visited > max_nodes:
            stats.capped = True
            break

        states = _safe(node.get_state_set)
        if states is None:
            continue
        if depth > 0 and not states.contains(S.SHOWING):
            stats.pruned_hidden += 1
            continue

        role = _safe(node.get_role)
        if role == R.DOCUMENT_WEB:
            ext = _extents(node)
            if ext:
                stats.docs.append(ext)
            in_web = True
        if depth > 0:
            col.consider(node, states, role, depth, in_web)

        if depth < max_depth:
            n = _safe(node.get_child_count, 0) or 0
            # push in reverse so traversal is document order
            for i in range(n - 1, -1, -1):
                child = _safe(lambda i=i: node.get_child_at_index(i))
                if child is not None:
                    stack.append((child, depth + 1, in_web))

    stats.seconds = time.monotonic() - t0
    return col.cands, stats


def _rule(states: list, roles: list | None = None):
    M = Atspi.CollectionMatchType
    return Atspi.MatchRule.new(
        Atspi.StateSet.new(states), M.ALL,
        {}, M.ALL,
        list(roles or []), M.ANY if roles else M.ALL,
        [], M.ALL,
        False,
    )


def _matches(coll, rule) -> list:
    return _safe(
        lambda: coll.get_matches(rule, Atspi.CollectionSortOrder.CANONICAL, 0, True), []
    ) or []


def collect_collection(frame, web_scaled: bool) -> tuple[list[Candidate], Stats] | None:
    """Ask the app for matching nodes in a few D-Bus calls (AT-SPI Collection).

    Returns None if the app doesn't implement Collection (e.g. GTK4). The tree
    structure is lost, so `in_web` can't be known per node: for Chromium apps
    (web_scaled=True) every node is treated as web content. Native Chromium
    widgets (e.g. Electron window controls) may then be misplaced.
    """
    coll = _safe(frame.get_collection_iface)
    if coll is None:
        return None
    t0 = time.monotonic()
    stats = Stats(method="collection")
    col = _Collector(stats)

    for ext in (_extents(d) for d in _matches(coll, _rule([S.SHOWING], [R.DOCUMENT_WEB]))):
        if ext:
            stats.docs.append(ext)

    queries = [
        _rule([S.SHOWING], sorted(ACTION_ROLES, key=int)),
        _rule([S.SHOWING, S.FOCUSABLE]),
        _rule([S.SHOWING, S.EDITABLE]),
    ]
    for q in queries:
        for node in _matches(coll, q):
            stats.visited += 1
            states = _safe(node.get_state_set)
            if states is None:
                continue
            col.consider(node, states, _safe(node.get_role), -1, web_scaled)

    stats.seconds = time.monotonic() - t0
    return col.cands, stats


def dump_tree(node, max_depth: int, depth: int = 0, out=None):
    """Print the raw tree (for exploring what an app exposes)."""
    import sys

    out = out or sys.stdout
    if depth > max_depth:
        return
    states = _safe(node.get_state_set)
    flags = []
    if states is not None:
        for s, tag in ((S.SHOWING, "S"), (S.FOCUSABLE, "F"), (S.EDITABLE, "E"), (S.ACTIVE, "A")):
            if states.contains(s):
                flags.append(tag)
    print(
        f"{'  ' * depth}{_safe(node.get_role_name, '?')} "
        f"{(_safe(node.get_name, '') or '')[:50]!r} "
        f"[{''.join(flags)}] {_extents(node)} {_actions(node) or ''}",
        file=out,
    )
    for i in range(_safe(node.get_child_count, 0) or 0):
        child = _safe(lambda i=i: node.get_child_at_index(i))
        if child is not None:
            dump_tree(child, max_depth, depth + 1, out)
