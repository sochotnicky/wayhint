# wayhint

Vimium-style keyboard hints for desktop apps on niri (Wayland), driven by the
AT-SPI accessibility tree.

Press a key and labels appear over the buttons, fields and links of the focused
window. Type a label to focus or activate that element. No mouse, and no pixel
guessing, because the targets come from the app's own widget tree.

## How positioning works

Wayland apps can't know where their window sits on screen, so AT-SPI's
`SCREEN` coordinates are unreliable. wayhint adds two things together:

- **Widget position inside its window.** AT-SPI `CoordType.WINDOW`, which the
  app knows.
- **Window position on the output.** niri IPC (`niri msg --json focused-window`
  → `layout.tile_pos_in_workspace_view + layout.window_offset_in_tile`).

The labels are drawn on a transparent `gtk4-layer-shell` overlay on the focused
output.

## Status

- [x] **M1: probe.** Match the niri window to its AT-SPI frame, collect
  candidates, and draw debug boxes to check alignment.
- [x] **M2: picker.** `wayhint pick`: hint labels, type to select,
  `do_action()` (press/click/jump/…) or `grab_focus()` for text fields.
  Still to do: a real-click fallback for elements with no usable action.
- [ ] **M3: fuzzy filter.** Type the element's name instead of the label.
- [ ] **M4: polish.** Per-toolkit offset calibration, popups and menus, caching,
  config file.

## NixOS

```sh
git add -A          # flakes only see files tracked by git
nix develop         # Python with PyGObject, typelibs, gtk4-layer-shell
python -m wayhint --list-apps
```

## Requirements (Arch package names)

`python-gobject`, `at-spi2-core`, `gtk4`, `gtk4-layer-shell`, and `niri` with
layout info in IPC. The click fallback (M2) will also need `ydotool`.

niri must be started via `niri-session` or a display manager, so the AT-SPI
bus is running. Tiled windows need a niri build newer than 26.04 (niri#4711);
26.04 reports positions only for floating windows.

## Picker

```sh
python -m wayhint pick --delay 2 -v   # from a terminal: focus the target within 2s
```

Type a label to press or click the element. Text fields get focus. Hold
Shift on the last key to only focus the element. Backspace undoes a key, Esc
cancels. Yellow labels are clickable elements and blue labels are text fields.

niri bind (until wayhint is packaged in the flake):

```kdl
binds {
    Mod+F { spawn "sh" "-c" "cd /data/projects/wayhint && nix develop -c python -m wayhint pick"; }
}
```

## Diagnostics

```sh
cd /data/projects/wayhint
python -m wayhint probe --list-apps         # which apps expose a tree?
python -m wayhint probe --delay 3           # focus the target within 3s, then read the table
python -m wayhint probe --delay 3 --show    # draw boxes over it (any key closes)
python -m wayhint probe --delay 3 --tree 8  # dump the raw tree
```

In the overlay, red boxes are actionable elements and blue boxes are editable
fields. If the boxes are shifted by a constant amount, note the offset. That is
the calibration M4 will handle.

## Electron apps (Mattermost, Signal, Slack…)

Chromium builds its accessibility tree only when it thinks an assistive
technology is present. Setting the AT-SPI bus's `IsEnabled` flag is enough.
No per-app command-line options are needed:

```sh
busctl --user call org.a11y.Bus /org/a11y/bus org.freedesktop.DBus.Properties Set ssv \
  org.a11y.Status IsEnabled b true
```

The flag only lasts for the current session. To set it at login, add this to
the niri config:

```kdl
spawn-at-startup "busctl" "--user" "call" "org.a11y.Bus" "/org/a11y/bus" "org.freedesktop.DBus.Properties" "Set" "ssv" "org.a11y.Status" "IsEnabled" "b" "true"
```

Apps check the flag when they start, so restart any Electron app that was
already running before it was set. If an app still doesn't show up in
`wayhint probe --list-apps`, try starting it with
`--force-renderer-accessibility`.

Things to watch for with Electron:

- Large trees are slow to walk. The walk stops after `--max-nodes` (8000 by
  default) and reports `capped=True`.
- Clickable `div`s may show up as `section` with a `click` action rather than
  as buttons.
- Whether the app runs as native Wayland or XWayland may change the window
  coordinates. Record which one you're on when you report results.
