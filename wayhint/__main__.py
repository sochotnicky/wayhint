"""wayhint probe — milestone 1: check that AT-SPI + niri coordinates line up.

    python -m wayhint --list-apps
    python -m wayhint --delay 3            # focus the target app, then read the table
    python -m wayhint --delay 3 --show     # also draw boxes over the window (any key closes)
    python -m wayhint --delay 3 --tree 6   # dump the raw accessibility tree
"""

from __future__ import annotations

import argparse
import ctypes.util
import json
import os
import sys
import time


def _ensure_layer_shell_preload() -> None:
    """gtk4-layer-shell must be loaded before libwayland-client; re-exec with LD_PRELOAD."""
    if os.environ.get("WAYHINT_PRELOADED"):
        return
    lib = os.environ.get("WAYHINT_LAYER_SHELL_LIB") or ctypes.util.find_library(
        "gtk4-layer-shell"
    )
    if not lib:
        sys.exit("wayhint: gtk4-layer-shell not found; install it or set "
                 "WAYHINT_LAYER_SHELL_LIB to the .so path (needed for --show)")
    env = dict(os.environ)
    env["LD_PRELOAD"] = f"{lib} {env.get('LD_PRELOAD', '')}".strip()
    env["WAYHINT_PRELOADED"] = "1"
    os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], env)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="wayhint", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--delay", type=float, default=0.0,
                   help="seconds to wait before probing (time to focus the target window)")
    p.add_argument("--show", action="store_true", help="draw debug boxes in an overlay")
    p.add_argument("--json", action="store_true", help="print candidates as JSON")
    p.add_argument("--tree", type=int, metavar="DEPTH", help="dump the raw tree to DEPTH")
    p.add_argument("--list-apps", action="store_true", help="list apps registered with AT-SPI")
    p.add_argument("--max-nodes", type=int, default=8000)
    p.add_argument("--origin", metavar="X,Y",
                   help="override the window's output-local position (logical px)")
    args = p.parse_args(argv)

    if args.show:
        _ensure_layer_shell_preload()

    from . import niri, tree  # imported after possible re-exec

    if args.list_apps:
        for a in tree.list_apps():
            print(f"pid={a['pid']:<8} windows={a['windows']:<3} "
                  f"toolkit={a['toolkit']:<10} {a['name']}")
        return 0

    if args.delay:
        print(f"wayhint: focus the target window, probing in {args.delay:g}s…", file=sys.stderr)
        time.sleep(args.delay)

    win = niri.focused_window()
    out = niri.focused_output()
    print(f"niri window : id={win.id} app_id={win.app_id} pid={win.pid} "
          f"floating={win.is_floating}", file=sys.stderr)
    print(f"              title={win.title!r}", file=sys.stderr)
    print(f"              origin(output-local)={win.origin} size={win.size}", file=sys.stderr)
    print(f"niri output : {out.name} logical={out.width}x{out.height}+{out.x}+{out.y} "
          f"scale={out.scale}", file=sys.stderr)

    app = tree.find_app(win.pid, win.app_id)
    if app is None:
        print("AT-SPI: no app matches this window's pid/app_id. Run --list-apps; "
              "Electron apps need --force-renderer-accessibility.", file=sys.stderr)
        return 2
    frame = tree.find_frame(app, win.title)
    if frame is None:
        print("AT-SPI: app has no windows exposed.", file=sys.stderr)
        return 2

    fext = tree.frame_extents(frame)
    print(f"AT-SPI frame: {frame.get_name()!r} extents(WINDOW)={fext}", file=sys.stderr)
    if fext and (fext[0], fext[1]) != (0, 0):
        print("  ! frame origin isn't 0,0 in WINDOW coords — likely a CSD/shadow offset",
              file=sys.stderr)
    if fext and win.size[0] and (fext[2], fext[3]) != tuple(win.size):
        print(f"  ! frame size {fext[2]}x{fext[3]} != niri window size "
              f"{win.size[0]}x{win.size[1]}", file=sys.stderr)

    if args.tree is not None:
        tree.dump_tree(frame, args.tree)
        return 0

    cands, stats = tree.collect(frame, bounds=win.size, max_nodes=args.max_nodes)
    print(f"walk        : visited={stats.visited} pruned_hidden={stats.pruned_hidden} "
          f"noise={stats.dropped_noise} capped={stats.capped} candidates={len(cands)} "
          f"took={stats.seconds * 1000:.0f}ms", file=sys.stderr)

    from .calib import calibrate
    cal, notes = calibrate(fext, win.size, out.scale, stats.docs)
    print(f"calibration : web_scale={cal.web_scale:g} margin={cal.margin} ({cal.source})",
          file=sys.stderr)
    for n in notes:
        print(f"  ! {n}", file=sys.stderr)

    if args.origin:
        ox, oy = (float(v) for v in args.origin.split(","))
    elif win.origin is not None:
        ox, oy = win.origin
    else:
        ox, oy = 0.0, 0.0
        print("  ! niri gave no window position; overlay is relative to the output corner. "
              "Use --origin X,Y to test.", file=sys.stderr)
        print(f"    niri layout: {json.dumps(win.raw.get('layout'))}", file=sys.stderr)

    ww, wh = win.size
    rows = []
    for c in cands:
        x, y, w, h = cal.to_window(c.x, c.y, c.w, c.h, c.in_web)
        if ww and (x >= ww or y >= wh or x + w <= 0 or y + h <= 0):
            continue  # outside the visible window
        rows.append((c, (x, y, w, h)))

    if args.json:
        print(json.dumps([
            {"i": i, "role": c.role, "name": c.name, "raw": [c.x, c.y, c.w, c.h],
             "window": [round(v, 1) for v in r], "output": [ox + r[0], oy + r[1], r[2], r[3]],
             "in_web": c.in_web, "actions": c.actions, "editable": c.editable,
             "focusable": c.focusable, "depth": c.depth}
            for i, (c, r) in enumerate(rows)
        ], indent=2))
    else:
        for i, (c, (x, y, w, h)) in enumerate(rows):
            print(f"{i:>4} {c.role[:14]:<14} {'W' if c.in_web else 'N'} "
                  f"win=({x:>7.1f},{y:>7.1f},{w:>5.0f}x{h:<5.0f}) "
                  f"{'E' if c.editable else ' '}{'F' if c.focusable else ' '} "
                  f"{c.name[:40]!r} {','.join(c.actions)[:30]}")

    if args.show:
        from .overlay import Box, show
        show(out.name, [Box(str(i), ox + x, oy + y, w, h, c.editable)
                        for i, (c, (x, y, w, h)) in enumerate(rows)])
    return 0


if __name__ == "__main__":
    sys.exit(main())
