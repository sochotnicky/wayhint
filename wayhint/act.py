"""Hint labels and acting on a chosen element via AT-SPI."""

from __future__ import annotations

DEFAULT_ALPHABET = "asdfjklghqweruiop"

# Most specific first. Chromium names: press, click, jump, open, doDefault, clickAncestor.
PREFERRED_ACTIONS = [
    "press", "click", "jump", "activate", "open", "toggle", "select",
    "doDefault", "clickAncestor",
]
NEVER_ACTIONS = {"showContextMenu"}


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


def activate(node, editable: bool, focus_only: bool = False) -> str:
    """Do the sensible thing for this element. Returns a short description."""
    if editable or focus_only:
        return "focus" if _grab_focus(node) else "focus (failed)"

    try:
        act = node.get_action_iface()
        names = [act.get_action_name(i) for i in range(act.get_n_actions())] if act else []
    except Exception:
        act, names = None, []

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
