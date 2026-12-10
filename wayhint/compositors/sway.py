"""sway backend (via `swaymsg -t get_tree` / `get_outputs`).

sway's IPC gives every container's `rect` in absolute layout coordinates
(including border and titlebar) and `window_rect`, the client's content area
relative to `rect`. The visible window corner on its output is therefore
rect + window_rect - output.rect.
"""

from __future__ import annotations

import json

from . import CompositorError, Output, Window, run_json

NAME = "sway"


def _msg(kind: str):
    return run_json(["swaymsg", "-r", "-t", kind], f"swaymsg -t {kind}")


def _find_focused(node: dict, output: dict | None = None):
    """Depth-first search for the focused node; returns (node, its output node)."""
    if node.get("type") == "output":
        output = node
    if node.get("focused"):
        return node, output
    for child in (*node.get("nodes", ()), *node.get("floating_nodes", ())):
        found = _find_focused(child, output)
        if found:
            return found
    return None


def _is_view(node: dict) -> bool:
    # Containers that hold a client have a pid; split containers and workspaces don't.
    return node.get("type") in ("con", "floating_con") and node.get("pid") is not None


def focused_window() -> Window:
    found = _find_focused(_msg("get_tree"))
    if not found or not _is_view(found[0]):
        raise CompositorError("no focused window")
    w, out = found
    rect = w.get("rect") or {}
    wr = w.get("window_rect") or {}
    origin = None
    if out is not None and rect:
        orect = out.get("rect") or {}
        origin = (
            float(rect.get("x", 0) + wr.get("x", 0) - orect.get("x", 0)),
            float(rect.get("y", 0) + wr.get("y", 0) - orect.get("y", 0)),
        )
    # Xwayland windows have no app_id; the X11 class is the closest equivalent.
    app_id = w.get("app_id") or (w.get("window_properties") or {}).get("class")
    return Window(
        id=w["id"],
        title=w.get("name") or "",
        app_id=app_id,
        pid=w.get("pid"),
        is_floating=w.get("type") == "floating_con",
        origin=origin,
        size=(int(wr.get("width", 0)), int(wr.get("height", 0))),
        raw=w,
    )


def focused_output() -> Output:
    o = next((o for o in _msg("get_outputs") if o.get("focused")), None)
    if not o:
        raise CompositorError("no focused output")
    r = o.get("rect") or {}
    return Output(
        name=o["name"],
        x=r.get("x", 0),
        y=r.get("y", 0),
        width=r.get("width", 0),
        height=r.get("height", 0),
        scale=o.get("scale") or 1.0,
    )


def no_origin_hint() -> str:
    return "sway gave no window position; pass --origin"


def debug_info(window: Window) -> str | None:
    keys = ("type", "rect", "window_rect", "deco_rect", "geometry", "shell")
    return "sway node: " + json.dumps({k: window.raw.get(k) for k in keys})
