# wayhint

Vimium-style keyboard hints for desktop apps on niri and sway (Wayland), driven by the
AT-SPI accessibility tree.

Press a key and labels appear over the buttons, fields and links of the focused
window. Type a label to focus or activate that element. No mouse, and no pixel
guessing, because the targets come from the app's own widget tree.

<p align="center">
  <img src="docs/screenshots/easyeffects.png" width="480"
       alt="wayhint labels over EasyEffects (Qt): yellow for clickable elements, blue for text fields">
</p>

## Compositors

niri and sway are supported. Everything compositor-specific lives in
`wayhint/compositors/`: a backend only has to report the focused window
(position on its output, size, pid, app_id) and that output's name and scale.
The backend is picked from the environment, and `WAYHINT_COMPOSITOR=<name>`
overrides it. The overlay needs layer-shell, so GNOME isn't an option without
extra work.

## How positioning works

Wayland apps can't know where their window sits on screen, so AT-SPI's
`SCREEN` coordinates are unreliable. wayhint adds two things together:

- **Widget position inside its window.** AT-SPI `CoordType.WINDOW`, which the
  app knows.
- **Window position on the output.** From the compositor's IPC:
  - niri: `niri msg --json focused-window` →
    `layout.tile_pos_in_workspace_view + layout.window_offset_in_tile`.
  - sway: `swaymsg -t get_tree` → focused node's `rect + window_rect`, minus
    its output's `rect`.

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

## Requirements

`python-gobject`, `at-spi2-core`, `gtk4`, `gtk4-layer-shell`, and either `niri`
with layout info in IPC or `sway` (`swaymsg` in PATH). The click fallback (M2) will also need `ydotool`.

niri must be started via `niri-session` or a display manager, so the AT-SPI
bus is running. Tiled windows need a niri build newer than 26.04 (http://github.com/niri-wm/niri/pull/4711);
26.04 reports positions only for floating windows.

On NixOS you need `services.gnome.at-spi2-core.enable` for this to work with GTK
apps. Your dbus also needs to advertise AT-SPI. You can manually enable by running:
`busctl --user call org.a11y.Bus /org/a11y/bus org.freedesktop.DBus.Properties Set ssv org.a11y.Status IsEnabled b true`
(only apps started after this will see it)

## Picker

```sh
python -m wayhint pick --delay 2 -v   # from a terminal: focus the target within 2s
```

Type a label to press or click the element. Text fields get focus. Modifiers
on the last key: **Shift** opens the element's context menu (right click),
**Ctrl** only focuses it. Backspace undoes a key, Esc cancels. Yellow labels
are clickable elements and blue labels are text fields. Once you type the first
key, the labels that still match also show their element's text, so you can
see what you're about to press. The text goes right of the label, or under or
over it when neighbours leave no room, and is shortened rather than covering
another label. Tab shows the text on every label.

The scan walks the accessibility tree, skipping hidden subtrees. If the walk
hits `--max-nodes`, it falls back to AT-SPI Collection, when the app supports
it. Add `--collection` to force Collection. `-v` shows which method ran and
how long it took. See `TODO.md` for what's planned.

## Daemon mode

```sh
wayhint daemon            # keep running (e.g. from niri spawn-at-startup)
wayhint daemon --status   # is it running?
wayhint daemon --stop
```

With the daemon running, `wayhint pick` doesn't load GTK at all. It sends its
options over a Unix socket (`$XDG_RUNTIME_DIR/wayhint.sock`), and the daemon,
which already has GTK and the AT-SPI connection up, scans, shows the overlay
and acts. `-v` output comes back to the `pick` process. Pressing the bind again
while labels are shown closes them. Without a daemon, or with `--no-daemon`,
`pick` works on its own as before.

The daemon runs the code it was started with, so restart it after editing
wayhint.

## Installing (Nix)

The flake exports `packages.<system>.default` (built from `package.nix`) and
`overlays.default`:

```sh
nix run github:sochotnicky/wayhint -- pick --delay 2 -v   # try without installing
```

The package wraps `wayhint` with the GObject typelibs and preloads
gtk4-layer-shell, so it starts without `nix develop`. `niri` and `sway` aren't
bundled, so `niri msg` / `swaymsg` always match the running compositor.

niri bind:

```kdl
binds {
    Mod+F { spawn "wayhint" "pick"; }
}
```

sway bind:

```
bindsym $mod+f exec wayhint pick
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

On Linux, Chromium has two separate accessibility switches:

1. **Registering with AT-SPI.** This is decided once, at app start, from
   `ACCESSIBILITY_ENABLED` / `GNOME_ACCESSIBILITY` / `QT_ACCESSIBILITY` = `1`,
   or else from the AT-SPI bus's `IsEnabled` flag. It has to be on *before* the
   app starts. Turn it on at login in the niri config:

   ```kdl
   spawn-at-startup "busctl" "--user" "call" "org.a11y.Bus" "/org/a11y/bus" "org.freedesktop.DBus.Properties" "Set" "ssv" "org.a11y.Status" "IsEnabled" "b" "true"
   ```

   Apps that autostart may launch before this runs. If so, use
   `ACCESSIBILITY_ENABLED=1` in their environment instead.

2. **Building the web content tree.** Without this, Chromium exposes only an
   app → frame skeleton. `--force-renderer-accessibility` forces it on, but it
   also switches on by itself when a client asks any Chromium object for its
   attributes (as Orca does). wayhint does that before scanning and waits up
   to 2 s for the tree on the first use, so no per-app flags should be needed.
   If `probe` warns that no web document was found, fall back to the flag.

Things to watch for with Electron:

- Large trees are slow to walk. The walk stops after `--max-nodes` (8000 by
  default) and reports `capped=True`.
- Clickable `div`s may show up as `section` with a `click` action rather than
  as buttons.
- Whether the app runs as native Wayland or XWayland may change the window
  coordinates. Record which one you're on when you report results.

## Related projects

[hints](https://github.com/AlfredoSequeida/hints) does the same job, Vimium-style
hints from the AT-SPI tree, and is more mature and broader. Prefer it if it
covers your setup. The main differences:

| | wayhint | hints |
|---|---|---|
| Compositors | niri and sway (backend interface ready for more) | X11 and several Wayland compositors (sway, Hyprland, niri, KDE, GNOME via an extension, …) |
| Clicking | AT-SPI actions (press, click, jump, context menu); no root, no setup | Real mouse events via uinput; one-time setup with sudo, plus a background service |
| Beyond clicking | Focus, right-click | Also hover, drag, scrolling and keyboard mouse movement |
| Apps without an accessibility tree | Not supported | OpenCV fallback (finds elements in a screenshot) |
| Electron / Chromium | Turns on Chromium's web tree itself; works out web-content scale, app zoom and the client-side shadow margin per window | Per-app scale settings in its config |

[wl-kbptr](https://github.com/moverest/wl-kbptr) is a different approach: it
moves the pointer with the keyboard over a grid of the screen, so it works in
any app, but it doesn't know what the elements are.
