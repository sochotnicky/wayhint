"""wayhint — Vimium-style keyboard hints over AT-SPI for Wayland (niri for now).

    wayhint pick                       # hint labels over the focused window; type one
    wayhint daemon                     # stay running; `pick` then starts instantly
    wayhint pick --delay 2             # (from a terminal) time to focus the target first
    wayhint probe --list-apps          # which apps expose an accessibility tree
    wayhint probe --delay 3 [--show]   # table of candidates (+ debug boxes)
    wayhint probe --delay 3 --tree 8   # raw tree dump

In `pick`: type the label to press/click the element (text fields get focus).
Hold Shift on the last key = context menu (right click), Ctrl = focus only.
Backspace = undo, Esc = cancel. After the first key, matching labels show
their element's text; Tab shows it on every label.
"""

from __future__ import annotations

import argparse
import ctypes.util
import json
import os
import sys
import time


def _ensure_layer_shell_preload() -> None:
    """gtk4-layer-shell must be loaded before libwayland-client; re-exec with LD_PRELOAD.

    The Nix package's wrapper already sets LD_PRELOAD and WAYHINT_PRELOADED=1, so
    the re-exec only happens when running from a checkout.
    """
    # Our overlay draws everything itself; skip the user's GTK theme (avoids theme
    # warnings). Must be set before GTK initialises.
    if not os.environ.get("WAYHINT_KEEP_THEME"):
        os.environ["GTK_THEME"] = "Adwaita"
    # Don't register our own overlay with AT-SPI. Otherwise, once the daemon has
    # shown a window, every scan also asks the daemon itself for its name, and it
    # can't answer while it is blocked in that scan (each pick waited for the
    # D-Bus timeout).
    os.environ.setdefault("GTK_A11Y", "none")
    if os.environ.get("WAYHINT_PRELOADED"):
        return
    lib = os.environ.get("WAYHINT_LAYER_SHELL_LIB") or ctypes.util.find_library(
        "gtk4-layer-shell"
    )
    if not lib:
        sys.exit("wayhint: gtk4-layer-shell not found; install it or set "
                 "WAYHINT_LAYER_SHELL_LIB to the .so path")
    env = dict(os.environ)
    env["LD_PRELOAD"] = f"{lib} {env.get('LD_PRELOAD', '')}".strip()
    env["WAYHINT_PRELOADED"] = "1"
    os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], env)


def _origin(arg: str | None):
    if not arg:
        return None
    x, y = (float(v) for v in arg.split(","))
    return (x, y)


def _pick_options(args) -> dict:
    return {"origin": _origin(args.origin), "max_nodes": args.max_nodes,
            "collection": args.collection, "alphabet": args.alphabet,
            "boxes": args.boxes, "verbose": args.verbose}


def cmd_pick(args) -> int:
    if args.delay:
        time.sleep(args.delay)

    if not args.no_daemon:
        from .client import request  # no GTK import: fast path
        reply = request("pick", _pick_options(args))
        if reply is not None:
            for line in reply.get("log", []):
                print(line, file=sys.stderr)
            return int(reply.get("exit", 2))

    _ensure_layer_shell_preload()
    from . import overlay, picker
    from .scan import ScanError

    opts = picker.Options.from_dict(_pick_options(args))
    try:
        p = picker.prepare(opts)
    except ScanError as e:
        print(f"wayhint: {e}", file=sys.stderr)
        return 2
    for line in p.log:
        print(line, file=sys.stderr)
    if not p.boxes:
        print("wayhint: nothing to hint in this window", file=sys.stderr)
        return 1

    choice = overlay.run(p.scan.out.name, p.boxes, mode="pick", alphabet=opts.alphabet,
                         show_boxes=opts.boxes)
    if choice is None:
        return 130
    time.sleep(0.05)  # let keyboard focus return to the app
    line = picker.apply(p, choice, opts)
    if opts.verbose:
        print(line, file=sys.stderr)
    return 0


def cmd_daemon(args) -> int:
    from .client import request, socket_path

    if args.stop:
        reply = request("quit")
        print("wayhint daemon: stopped" if reply is not None else "wayhint daemon: not running",
              file=sys.stderr)
        return 0
    if args.status:
        running = request("ping") is not None
        print(f"wayhint daemon: {'running' if running else 'not running'} ({socket_path()})")
        return 0 if running else 1

    _ensure_layer_shell_preload()
    from . import daemon
    return daemon.main()


def cmd_probe(args) -> int:
    if args.show:
        _ensure_layer_shell_preload()
    from . import tree
    from .scan import ScanError, print_header, scan

    if args.list_apps:
        for a in tree.list_apps():
            print(f"pid={a['pid']:<8} windows={a['windows']:<3} "
                  f"toolkit={a['toolkit']:<10} {a['name']}")
        return 0

    if args.delay:
        print(f"wayhint: focus the target window, probing in {args.delay:g}s…", file=sys.stderr)
        time.sleep(args.delay)

    if args.windows:
        from . import compositors
        try:
            win = compositors.detect().focused_window()
        except compositors.CompositorError as e:
            print(f"wayhint: {e}", file=sys.stderr)
            return 2
        app = tree.find_app(win.pid, win.app_id)
        if app is None:
            print("wayhint: no AT-SPI app for the focused window", file=sys.stderr)
            return 2
        for i, w in enumerate(app.children()):
            print(f"--- window {i}")
            tree.dump_tree(w, args.tree if args.tree is not None else 3)
        return 0

    if args.tree is not None:
        from . import compositors
        try:
            win = compositors.detect().focused_window()
        except compositors.CompositorError as e:
            print(f"wayhint: {e}", file=sys.stderr)
            return 2
        app = tree.find_app(win.pid, win.app_id)
        frame = app and tree.find_frame(app, win.title)
        if not frame:
            print("wayhint: no AT-SPI frame for the focused window", file=sys.stderr)
            return 2
        tree.dump_tree(frame, args.tree)
        return 0

    try:
        s = scan(_origin(args.origin), args.max_nodes, force_collection=args.collection)
    except ScanError as e:
        print(f"wayhint: {e}", file=sys.stderr)
        return 2
    print_header(s)
    ox, oy = s.origin

    if args.json:
        print(json.dumps([
            {"i": i, "role": it.cand.role, "name": it.cand.name,
             "raw": [it.cand.x, it.cand.y, it.cand.w, it.cand.h],
             "window": [round(v, 1) for v in (it.x, it.y, it.w, it.h)],
             "output": [ox + it.x, oy + it.y, it.w, it.h], "in_web": it.cand.in_web,
             "actions": it.cand.actions, "editable": it.cand.editable}
            for i, it in enumerate(s.items)
        ], indent=2))
    else:
        for i, it in enumerate(s.items):
            c = it.cand
            print(f"{i:>4} {c.role[:14]:<14} {'W' if c.in_web else 'N'} "
                  f"win=({it.x:>7.1f},{it.y:>7.1f},{it.w:>5.0f}x{it.h:<5.0f}) "
                  f"{'E' if c.editable else ' '}{'F' if c.focusable else ' '} "
                  f"{c.name[:40]!r} {','.join(c.actions)[:30]}")

    if args.show:
        from .overlay import Box, show
        show(s.out.name, [Box(str(i), ox + it.x, oy + it.y, it.w, it.h, it.cand.editable)
                          for i, it in enumerate(s.items)])
    return 0


def main(argv: list[str] | None = None) -> int:
    from .act import DEFAULT_ALPHABET

    argv = sys.argv[1:] if argv is None else argv
    # backwards compat: `wayhint --show` etc. means `wayhint probe ...`
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv = ["probe", *argv]

    p = argparse.ArgumentParser(prog="wayhint", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--delay", type=float, default=0.0,
                        help="seconds to wait first (time to focus the target window)")
    common.add_argument("--origin", metavar="X,Y",
                        help="override the window's output-local position (logical px)")
    common.add_argument("--max-nodes", type=int, default=8000)
    common.add_argument("--collection", action="store_true",
                        help="use AT-SPI Collection instead of the tree walk (default: only "
                             "when the walk hits --max-nodes)")

    pk = sub.add_parser("pick", parents=[common], help="show hints and act on the choice")
    pk.add_argument("--alphabet", default=DEFAULT_ALPHABET, help="hint characters")
    pk.add_argument("--boxes", action="store_true", help="also outline each target")
    pk.add_argument("-v", "--verbose", action="store_true", help="diagnostics on stderr")
    pk.add_argument("--no-daemon", action="store_true",
                    help="run in this process even if `wayhint daemon` is running")
    pk.set_defaults(func=cmd_pick)

    dm = sub.add_parser("daemon", help="stay running for instant `pick` (Unix socket)")
    dm.add_argument("--stop", action="store_true", help="stop a running daemon")
    dm.add_argument("--status", action="store_true", help="is a daemon running?")
    dm.set_defaults(func=cmd_daemon)

    pr = sub.add_parser("probe", parents=[common], help="diagnostics")
    pr.add_argument("--show", action="store_true", help="draw debug boxes in an overlay")
    pr.add_argument("--json", action="store_true", help="print candidates as JSON")
    pr.add_argument("--tree", type=int, metavar="DEPTH", help="dump the raw tree to DEPTH")
    pr.add_argument("--list-apps", action="store_true", help="list apps registered with AT-SPI")
    pr.add_argument("--windows", action="store_true",
                    help="dump all AT-SPI windows of the focused app (default depth 3; "
                         "use --tree N) — e.g. to see how an open context menu shows up")
    pr.set_defaults(func=cmd_probe)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
