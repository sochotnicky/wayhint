"""Compositor backends: which window is focused, where it is, and on which output.

This is the only compositor-specific part of wayhint. Everything else (AT-SPI,
calibration, overlay, actions, daemon) works from the two records below.

A backend is a module in this package with:

    NAME: str
    focused_window() -> Window
    focused_output() -> Output          # the output the focused window is on
    no_origin_hint() -> str             # shown when Window.origin is None
    debug_info(window) -> str | None    # extra line for `probe` when origin is unknown

detect() picks the backend from the environment; WAYHINT_COMPOSITOR overrides.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
from dataclasses import dataclass
from types import ModuleType


class CompositorError(RuntimeError):
    pass


@dataclass
class Window:
    id: int | str
    title: str
    app_id: str | None
    pid: int | None
    is_floating: bool
    # Top-left of the window's visible geometry (no client-side shadow), in
    # output-local logical px. None if the compositor can't say.
    origin: tuple[float, float] | None
    # Size of the visible geometry in logical px. Calibration compares the
    # AT-SPI frame against this to find the shadow margin.
    size: tuple[int, int]
    raw: dict


@dataclass
class Output:
    name: str  # connector name, matched against GdkMonitor.get_connector()
    x: int
    y: int
    width: int  # logical px
    height: int
    scale: float


# Environment variable each compositor sets -> backend module name.
_DETECT = [
    ("NIRI_SOCKET", "niri"),
    ("SWAYSOCK", "sway"),
]

_backend: ModuleType | None = None


def detect() -> ModuleType:
    global _backend
    if _backend is not None:
        return _backend
    name = os.environ.get("WAYHINT_COMPOSITOR")
    if not name:
        name = next((mod for var, mod in _DETECT if os.environ.get(var)), None)
    if not name:
        supported = ", ".join(mod for _, mod in _DETECT)
        raise CompositorError(
            f"unsupported compositor (supported: {supported}); "
            "set WAYHINT_COMPOSITOR to force one"
        )
    try:
        _backend = importlib.import_module(f"{__name__}.{name}")
    except ModuleNotFoundError as e:
        raise CompositorError(f"no wayhint backend for compositor {name!r}") from e
    return _backend


def run_json(cmd: list[str], what: str):
    """Run a compositor CLI and parse its JSON output."""
    # Don't pass our gtk4-layer-shell LD_PRELOAD on to the compositor's CLI.
    env = {k: v for k, v in os.environ.items() if k != "LD_PRELOAD"}
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True,
                              timeout=2, env=env)
    except FileNotFoundError as e:
        raise CompositorError(f"`{cmd[0]}` not found in PATH") from e
    except subprocess.CalledProcessError as e:
        raise CompositorError(f"{what}: {e.stderr.strip() or e}") from e
    except subprocess.TimeoutExpired as e:
        raise CompositorError(f"{what}: timed out") from e
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise CompositorError(f"{what}: unexpected output") from e
