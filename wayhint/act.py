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
    return node.grab_focus()


_REAL = [a for a in PREFERRED_ACTIONS if a != "clickAncestor"]


def _real_action_below(node, max_depth: int = 4):
    """Breadth-first search for a descendant with a real action (link/button inside a row)."""
    frontier = [node]
    for _ in range(max_depth):
        nxt = []
        for n in frontier:
            for ch in n.children():
                names = ch.actions()
                for want in _REAL:
                    if want in names:
                        return ch, names.index(want), want
                nxt.append(ch)
        frontier = nxt
    return None


def _context_menu(node) -> str:
    """Open the element's context menu (the AT-SPI equivalent of a right click)."""
    for target in (node, node.parent()):
        if target is None:
            continue
        names = target.actions()
        lower = [n.lower() for n in names]
        for want in CONTEXT_ACTIONS:
            if want.lower() in lower:
                ok = target.do_action(lower.index(want.lower()))
                where = "" if target is node else " (on parent)"
                return f"context menu via {names[lower.index(want.lower())]}{where}" + (
                    "" if ok else " (failed)")
    return "no context-menu action (needs a real right click; see TODO)"


def activate(node, editable: bool, mode: str = PRIMARY) -> str:
    """Do the sensible thing for this element (an a11y.Node). Returns a short
    description.

    mode: PRIMARY = press/click (text fields: focus), SECONDARY = context menu,
    FOCUS = only move keyboard focus there.
    """
    if mode == SECONDARY:
        return _context_menu(node)
    if editable or mode == FOCUS:
        return "focus" if _grab_focus(node) else "focus (failed)"

    names = node.actions()

    if not any(a in names for a in _REAL):
        # Wrapper rows (Chromium "clickAncestor") often don't react; use the real
        # link/button inside instead.
        found = _real_action_below(node)
        if found:
            ch, idx, want = found
            ok = ch.do_action(idx)
            return f"child action {want}" + ("" if ok else " (failed)")

    for want in PREFERRED_ACTIONS:
        if want in names:
            ok = node.do_action(names.index(want))
            return f"action {want}" + ("" if ok else " (failed)")
    for i, name in enumerate(names):
        if name not in NEVER_ACTIONS:
            ok = node.do_action(i)
            return f"action {name}" + ("" if ok else " (failed)")

    return "focus" if _grab_focus(node) else "nothing to do"
