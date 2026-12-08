"""Hint labels and acting on a chosen element via AT-SPI."""

from __future__ import annotations

DEFAULT_ALPHABET = "asdfjklghqweruiop"

# Most specific first. Chromium names: press, click, jump, open, doDefault, clickAncestor.
PREFERRED_ACTIONS = [
    "press", "click", "jump", "activate", "open", "toggle", "select",
    "doDefault", "clickAncestor",
]
# Context-menu actions: Chromium/Electron "showContextMenu", Qt "ShowMenu", others "menu".
CONTEXT_ACTIONS = ["showContextMenu", "ShowMenu", "showMenu", "menu", "popup"]
NEVER_ACTIONS = set(CONTEXT_ACTIONS)

PRIMARY, SECONDARY, FOCUS = "primary", "secondary", "focus"


def make_labels(n: int, alphabet: str = DEFAULT_ALPHABET) -> list[str]:
    """Prefix-free labels, as short as possible (Vimium's scheme)."""
    if n <= 0:
        return []
    labels = [""]
    offset = 0
    while len(labels) - offset < n or offset == 0:
        prefix = labels[offset]
        offset += 1
        labels.extend(prefix + c for c in alphabet)
    return labels[offset:offset + n]


def _grab_focus(node) -> bool:
    try:
        comp = node.get_component_iface()
        return bool(comp and comp.grab_focus())
    except Exception:
        return False


_REAL = [a for a in PREFERRED_ACTIONS if a != "clickAncestor"]


def _real_action_below(node, max_depth: int = 4):
    """Breadth-first search for a descendant with a real action (link/button inside a row)."""
    frontier = [node]
    for _ in range(max_depth):
        nxt = []
        for n in frontier:
            try:
                count = n.get_child_count()
            except Exception:
                continue
            for i in range(count):
                try:
                    ch = n.get_child_at_index(i)
                    act = ch.get_action_iface()
                    names = [act.get_action_name(j) for j in range(act.get_n_actions())] if act else []
                except Exception:
                    continue
                for want in _REAL:
                    if want in names:
                        return ch, act, names.index(want), want
                nxt.append(ch)
        frontier = nxt
    return None


def _action_names(node):
    try:
        act = node.get_action_iface()
        names = [act.get_action_name(i) for i in range(act.get_n_actions())] if act else []
    except Exception:
        act, names = None, []
    return act, names


def _context_menu(node) -> str:
    """Open the element's context menu (the AT-SPI equivalent of a right click)."""
    for target in (node, getattr(node, "get_parent", lambda: None)()):
        if target is None:
            continue
        act, names = _action_names(target)
        lower = [n.lower() for n in names]
        for want in CONTEXT_ACTIONS:
            if want.lower() in lower:
                ok = act.do_action(lower.index(want.lower()))
                where = "" if target is node else " (on parent)"
                return f"context menu via {names[lower.index(want.lower())]}{where}" + (
                    "" if ok else " (failed)")
    return "no context-menu action (needs a real right click; see TODO)"


def activate(node, editable: bool, mode: str = PRIMARY) -> str:
    """Do the sensible thing for this element. Returns a short description.

    mode: PRIMARY = press/click (text fields: focus), SECONDARY = context menu,
    FOCUS = only move keyboard focus there.
    """
    if mode == SECONDARY:
        return _context_menu(node)
    if editable or mode == FOCUS:
        return "focus" if _grab_focus(node) else "focus (failed)"

    act, names = _action_names(node)

    if not any(a in names for a in _REAL):
        # Wrapper rows (Chromium "clickAncestor") often don't react; use the real
        # link/button inside instead.
        found = _real_action_below(node)
        if found:
            _ch, cact, idx, want = found
            ok = cact.do_action(idx)
            return f"child action {want}" + ("" if ok else " (failed)")

    for want in PREFERRED_ACTIONS:
        if want in names:
            ok = act.do_action(names.index(want))
            return f"action {want}" + ("" if ok else " (failed)")
    for i, name in enumerate(names):
        if name not in NEVER_ACTIONS:
            ok = act.do_action(i)
            return f"action {name}" + ("" if ok else " (failed)")

    return "focus" if _grab_focus(node) else "nothing to do"
