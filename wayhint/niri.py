"""Minimal niri IPC helpers (via `niri msg --json`)."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass


class NiriError(RuntimeError):
    pass


def _msg(*args: str):
    try:
        # Don't pass our gtk4-layer-shell LD_PRELOAD on to `niri msg`.
        env = {k: v for k, v in os.environ.items() if k != "LD_PRELOAD"}
        proc = subprocess.run(
            ["niri", "msg", "--json", *args],
            capture_output=True,
            text=True,
            check=True,
            timeout=2,
            env=env,
        )
    except FileNotFoundError as e:
        raise NiriError("`niri` not found in PATH") from e
    except subprocess.CalledProcessError as e:
        raise NiriError(e.stderr.strip() or str(e)) from e
    return json.loads(proc.stdout)


@dataclass
class FocusedWindow:
    id: int
    title: str
    app_id: str | None
    pid: int | None
    is_floating: bool
    # Top-left of the window's visual geometry, in output-local logical px.
    # None when niri doesn't report a position (e.g. window not in view).
    origin: tuple[float, float] | None
    size: tuple[int, int]
    raw: dict


def focused_window() -> FocusedWindow:
    w = _msg("focused-window")
    if not w:
        raise NiriError("no focused window")
    layout = w.get("layout")
    if layout is None:
        raise NiriError(
            "niri did not report window layout; upgrade niri (needs layout info in IPC)"
        )
    tile = layout.get("tile_pos_in_workspace_view")
    off = layout.get("window_offset_in_tile") or (0.0, 0.0)
    origin = (tile[0] + off[0], tile[1] + off[1]) if tile else None
    size = tuple(layout.get("window_size") or (0, 0))
    return FocusedWindow(
        id=w["id"],
        title=w.get("title") or "",
        app_id=w.get("app_id"),
        pid=w.get("pid"),
        is_floating=bool(w.get("is_floating")),
        origin=origin,
        size=size,  # type: ignore[arg-type]
        raw=w,
    )


@dataclass
class Output:
    name: str
    x: int
    y: int
    width: int
    height: int
    scale: float


def focused_output() -> Output:
    o = _msg("focused-output")
    if not o:
        raise NiriError("no focused output")
    lg = o.get("logical") or {}
    return Output(
        name=o["name"],
        x=lg.get("x", 0),
        y=lg.get("y", 0),
        width=lg.get("width", 0),
        height=lg.get("height", 0),
        scale=lg.get("scale", 1.0),
    )
