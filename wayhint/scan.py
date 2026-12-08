"""One pass: focused window (compositor backend) + AT-SPI walk + calibration
-> window-local hint items."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field

from . import compositors, tree
from .calib import Calibration, calibrate


class ScanError(RuntimeError):
    pass


@dataclass
class Item:
    cand: tree.Candidate
    x: float  # window-local logical px (origin = visual window corner)
    y: float
    w: float
    h: float


@dataclass
class Scan:
    win: compositors.Window
    out: compositors.Output
    origin: tuple[float, float]
    origin_known: bool
    frame_ext: tuple | None
    cal: Calibration
    stats: tree.Stats
    items: list[Item]
    notes: list[str] = field(default_factory=list)


def scan(origin_override: tuple[float, float] | None = None, max_nodes: int = 8000,
         wake_timeout: float = 2.0, force_collection: bool = False) -> Scan:
    try:
        wm = compositors.detect()
        win = wm.focused_window()
        out = wm.focused_output()
    except compositors.CompositorError as e:
        raise ScanError(str(e)) from e

    app = tree.find_app(win.pid, win.app_id)
    if app is None:
        raise ScanError(
            f"no AT-SPI app for pid={win.pid} app_id={win.app_id}. Run `wayhint probe "
            "--list-apps`. Electron apps register only if the AT-SPI bus IsEnabled flag "
            "(or ACCESSIBILITY_ENABLED=1) was set before they started (see README)."
        )
    frame = tree.find_frame(app, win.title)
    if frame is None:
        raise ScanError("app exposes no windows over AT-SPI")

    fext = tree.frame_extents(frame)
    chromium = tree.is_chromium(app)
    if chromium:
        tree.wake_chromium(frame)

    def gather():
        # The walk prunes hidden subtrees and keeps the tree structure (needed to tell
        # native from web nodes), and measured faster on Mattermost (107 vs 130 ms).
        # Collection is the fallback for trees too big to walk.
        if not force_collection:
            res = tree.collect(frame, bounds=win.size, max_nodes=max_nodes)
            if not res[1].capped:
                return res
        res = tree.collect_collection(frame, web_scaled=chromium)
        if res is not None and res[0]:
            return res
        return tree.collect(frame, bounds=win.size, max_nodes=max_nodes)

    cands, stats = gather()
    if chromium and not stats.docs:
        # First call after app start: the web tree is being built; poll briefly.
        deadline = time.monotonic() + wake_timeout
        while not stats.docs and time.monotonic() < deadline:
            time.sleep(0.15)
            cands, stats = gather()
    cal, notes = calibrate(fext, win.size, out.scale, stats.docs, chromium=chromium)
    if chromium and not stats.docs:
        notes.append("Chromium app exposes no web document (tree didn't wake up); "
                     "try starting it with --force-renderer-accessibility")

    if origin_override is not None:
        origin, known = origin_override, True
    elif win.origin is not None:
        origin, known = win.origin, True
    else:
        origin, known = (0.0, 0.0), False
        notes.append(wm.no_origin_hint())

    ww, wh = win.size
    items = []
    for c in cands:
        x, y, w, h = cal.to_window(c.x, c.y, c.w, c.h, c.in_web)
        if ww and (x >= ww or y >= wh or x + w <= 0 or y + h <= 0):
            continue
        items.append(Item(c, x, y, w, h))

    return Scan(win, out, origin, known, fext, cal, stats, items, notes)


def print_header(s: Scan, file=sys.stderr) -> None:
    w, o = s.win, s.out
    print(f"window      : id={w.id} app_id={w.app_id} pid={w.pid} floating={w.is_floating}",
          file=file)
    print(f"              title={w.title!r}", file=file)
    print(f"              origin={w.origin} size={w.size}", file=file)
    print(f"output      : {o.name} logical={o.width}x{o.height}+{o.x}+{o.y} scale={o.scale}",
          file=file)
    print(f"AT-SPI frame: extents(WINDOW)={s.frame_ext}", file=file)
    st = s.stats
    print(f"scan        : method={st.method} visited={st.visited} pruned_hidden={st.pruned_hidden} "
          f"noise={st.dropped_noise} capped={st.capped} candidates={len(s.items)} "
          f"took={st.seconds * 1000:.0f}ms", file=file)
    print(f"calibration : web_scale={s.cal.web_scale:g} margin={s.cal.margin} "
          f"({s.cal.source})", file=file)
    for n in s.notes:
        print(f"  ! {n}", file=file)
    if not s.origin_known:
        extra = compositors.detect().debug_info(w)
        if extra:
            print(f"    {extra}", file=file)
