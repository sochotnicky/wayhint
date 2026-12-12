# wayhint TODO

## Now
- [x] Right-click via AT-SPI: Shift + label runs `showContextMenu` / `ShowMenu` / `menu`
      (on the element, else its parent). Ctrl + label = focus only.
- [x] AT-SPI Collection scan (`get_matches`). Measured on Mattermost: 130 ms vs 107 ms
      for the walk, same 193 hints, but native widgets misplaced (no tree structure).
      So the walk is the default; Collection runs only when the walk is capped, or with
      `--collection`. Re-measure on a big Slack workspace.
- [x] Shift+label (AT-SPI `showContextMenu`) opens context menus in Signal.
- [ ] Slack ignores the AT-SPI click on sidebar items, but the click focuses the item, so
      label + Enter works. Kept manual for now. If it gets annoying: focus + Enter /
      Shift+F10 via wtype, per-app table + `--via` (draft exists, not merged).
- [ ] Mattermost: `showContextMenu` reports success but no menu appears, although a real
      right-click shows one (Select All / Copy Link / Open in new tab…). Fallbacks to try:
      focus + Shift+F10 via `wtype` (virtual keyboard, no root), else a real right-click
      via the virtual-pointer protocol. Possibly a per-app rule ("right_click": "keyboard").
- [x] Context menus: hinting an open context menu works as-is (checked in Signal).
      The overlay doesn't close the popup.

## Next
- [ ] Overlapping labels: layers toggled with Space (as in hints), or nudge labels apart.
- [ ] Labels cover the start of element text (e.g. "FQtus Reporter"): place them left of /
      above the element when there's room, make them translucent, or show the full name
      of the element being typed.
- [x] Firefox: labels were shifted by its frame offset (fixed: add the frame position).
- [x] Feishin: web content at 2x (app zoom on top of output scale 1.5); scale is now
      measured from a full-width web document when it exceeds the output scale.
- [x] Packaging: `package.nix` written (wrapGAppsHook4, LD_PRELOAD in the wrapper, no
      re-exec); flake.nix to paste by hand. Then wire into homelab: flake input,
      home.packages, niri bind, `ACCESSIBILITY_ENABLED=1` in session variables.
      Measure keypress → labels with `pick -v`.
- [x] Daemon mode: `wayhint daemon` keeps GTK + AT-SPI warm; `pick` talks to it over a
      Unix socket (client starts in ~60 ms, no GTK import), falls back to one-shot.
- [x] Start the daemon at login (niri spawn-at-startup or a systemd user service).
- [x] Measure keypress -> labels with and without the daemon.
- [ ] Per-app rules in a config file (include/exclude roles, scale override, alphabet).
- [ ] Real pointer fallback via the Wayland virtual-pointer protocol (no uinput/sudo),
      for elements with no working action, and for hover/drag.

## Other compositors
- [x] Backend interface: `wayhint/compositors/` (focused window + output); niri backend.
      Detection via env (`NIRI_SOCKET`), `WAYHINT_COMPOSITOR` overrides.
- [x] sway backend: `swaymsg -t get_tree` (rect + window_rect) and `get_outputs`.
      Checked on headless sway (gaps, borders, floating, scale 1.5) against a grim
      screenshot. Still to check on a real session: Xwayland apps, CSD shadows on
      floating GTK windows, tabbed/stacked titlebars.
- [ ] Generic fallback for compositors without position IPC (labwc, dwl, other
      wlroots ones), via `pywayland`: capture the focused toplevel with
      `ext-image-copy-capture-v1` + `ext-foreign-toplevel-image-capture-source-v1`
      (wlroots >= 0.19), capture its output, and find the window image inside the
      output image (exact pixel match, e.g. row signatures or `cv2.matchTemplate`).
      Pick the toplevel via `ext-foreign-toplevel-list` (+ wlr-foreign-toplevel for
      the activated state). Caveats: fractional scaling, occluded windows, cost per
      pick. Ship as an opt-in backend (`WAYHINT_COMPOSITOR=screencopy`).
- [ ] Hyprland backend: `hyprctl -j activewindow` / `monitors`.
- [ ] KDE: needs a KWin script for geometry (see hints' plasmashell backend).
- GNOME: no layer-shell, so the overlay would need a Shell extension. Out of scope for now.
- Check per backend: window size must be the visible geometry (no shadow), like niri's
  `window_size`, or calibration's margin math is off.

## Later / ideas
- [ ] Fuzzy filter: type part of an element's name instead of its label.
- [ ] Repeat count (`2` + label = do the action twice).
- [ ] App checks. Working: Mattermost, Slack, Signal, Feishin (Electron), Firefox,
      tremotesf (Qt), qalculate-gtk
- [ ] Silence harmless warnings (atspi cache, portal) in non-verbose mode.

## Blocked / upstream
- Tiled windows need niri > 26.04 (niri#4711) for `tile_pos_in_workspace_view`.
  Done: niri from git (0a4060e, homelab overlay via the `niri-src` input) places
  hints correctly on tiled windows without `--origin`. Drop the overlay once a
  niri release includes #4711.
- Possible PRs to AlfredoSequeida/hints: `window_offset_in_tile` in `niri.py`, Chromium
  tree wake-up, Electron web-content scale + shadow margin calibration.

## Findings worth remembering
- Scan speed is bound by D-Bus round trips, not by the app: Firefox answers in ~85 µs
  but a blocking call costs several times that. `a11y.py` talks to the a11y bus directly
  and keeps requests in flight (`Batch`): Firefox 190 → 61 ms, Claude desktop
  (Chromium) 334 → 114 ms per pick, same hints. It also avoids libatspi's object cache,
  which would serve stale data in the long-lived daemon. Firefox's `GetActions` returns
  junk (`;;`), so action names come from `NActions` + `GetName(i)`.
- The daemon must not query itself: once it has shown an overlay, GTK registers it with
  AT-SPI, and asking it for its name while it is blocked in the scan waits for the D-Bus
  timeout (~2 s per pick, every app). `GTK_A11Y=none` for wayhint, and app lookup skips
  our own pid.
- Calibration per app (output scale 1.5):
  - Mattermost: web doc fills the window -> scale 1.5, margin from the doc (16/10).
  - Slack: native menu bar above the web view -> scale 1.5 from doc width, margin
    from the frame (22/22).
  - Feishin: web doc at 2x (app zoom 1.33) -> scale measured from doc width.
  - Firefox: everything logical; frame reported at (26, 23) -> margin = frame position.
- Chromium on Linux: registers with AT-SPI at startup if `ACCESSIBILITY_ENABLED=1`
  (or the bus `IsEnabled` flag) is set; it builds the web tree lazily once a client calls
  GetAttributes/GetRelationSet. wayhint does that, so no `--force-renderer-accessibility`.
- Electron at output scale 1.5: web nodes report WINDOW coords in physical px (×1.5),
  native nodes in logical px; both relative to the surface incl. CSD shadow (16/10 px).
