"""niri backend (via `niri msg --json`)."""

from __future__ import annotations

import json

from . import CompositorError, Output, Window, run_json

NAME = "niri"


def _msg(*args: str):
    return run_json(["niri", "msg", "--json", *args], f"niri msg {' '.join(args)}")


def focused_window() -> Window:
    w = _msg("focused-window")
    if not w:
        raise CompositorError("no focused window")
    layout = w.get("layout")
    if layout is None:
        raise CompositorError(
            "niri did not report window layout; upgrade niri (needs layout info in IPC)"
        )
    # Visible window corner = tile position + window offset inside the tile
    # (the tile includes niri's border).
    tile = layout.get("tile_pos_in_workspace_view")
    off = layout.get("window_offset_in_tile") or (0.0, 0.0)
    origin = (tile[0] + off[0], tile[1] + off[1]) if tile else None
    size = tuple(layout.get("window_size") or (0, 0))
    return Window(
        id=w["id"],
        title=w.get("title") or "",
        app_id=w.get("app_id"),
        pid=w.get("pid"),
        is_floating=bool(w.get("is_floating")),
        origin=origin,
        size=size,  # type: ignore[arg-type]
        raw=w,
    )


def focused_output() -> Output:
    o = _msg("focused-output")
    if not o:
        raise CompositorError("no focused output")
    lg = o.get("logical") or {}
    return Output(
        name=o["name"],
        x=lg.get("x", 0),
        y=lg.get("y", 0),
        width=lg.get("width", 0),
        height=lg.get("height", 0),
        scale=lg.get("scale", 1.0),
    )


def no_origin_hint() -> str:
    return ("niri gave no window position (tiled windows on niri <= 26.04, niri#4711); "
            "float the window, pass --origin, or upgrade niri")


def debug_info(window: Window) -> str | None:
    return f"niri layout: {json.dumps(window.raw.get('layout'))}"
