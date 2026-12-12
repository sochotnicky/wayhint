"""Fullscreen transparent layer-shell overlay, in two modes:

* debug: numbered boxes, any key closes (used by `wayhint probe --show`);
* pick:  hint labels; type to narrow, Backspace to undo, Esc to cancel.
         Modifier held on the last key: Shift = context menu (right click),
         Ctrl = only focus the element. Once a key is typed, the remaining
         labels also show their element's text; Tab shows it on all labels.

Requires gtk4-layer-shell LD_PRELOADed before libwayland-client (handled in __main__).
"""

from __future__ import annotations

from dataclasses import dataclass

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, Gtk  # noqa: E402
from gi.repository import Gtk4LayerShell as LS  # noqa: E402


@dataclass
class Box:
    label: str
    x: float  # output-local logical px
    y: float
    w: float
    h: float
    editable: bool = False
    name: str = ""  # the element's own text, shown next to the label


@dataclass
class Choice:
    label: str
    mode: str  # act.PRIMARY / act.SECONDARY / act.FOCUS


def _find_monitor(name: str):
    monitors = Gdk.Display.get_default().get_monitors()
    for i in range(monitors.get_n_items()):
        m = monitors.get_item(i)
        if m.get_connector() == name:
            return m
    return None


_css_done = False


def _transparent_css():
    global _css_done
    if _css_done:
        return
    _css_done = True
    css = "window, window.background { background: transparent; }"
    provider = Gtk.CssProvider()
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(css)
    else:
        provider.load_from_data(css.encode(), -1)
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


class _State:
    def __init__(self, boxes, mode, alphabet, show_boxes):
        self.boxes = boxes
        self.mode = mode
        self.alphabet = alphabet
        self.show_boxes = show_boxes
        self.typed = ""
        self.show_names = False  # Tab: show every label's text, not just matches
        self.result: Choice | None = None


def _draw_debug(cr, st: _State):
    cr.select_font_face("monospace", 0, 1)
    cr.set_font_size(12)
    for b in st.boxes:
        cr.set_source_rgba(*((0.2, 0.6, 1.0, 0.9) if b.editable else (1.0, 0.3, 0.3, 0.9)))
        cr.set_line_width(1.5)
        cr.rectangle(b.x, b.y, b.w, b.h)
        cr.stroke()
        _pill(cr, b.x, b.y, "", b.label)


NAME_MAX = 40
_ENOUGH = 16  # characters of a name that make a spot good enough to stop looking
_PAD, _PILL_H = 4, 18
# Bidi isolates and other invisible format characters (Signal wraps names in
# U+2068/U+2069); the toy cairo text API would draw them as boxes.
_INVISIBLE = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
                                    "\u2066\u2067\u2068\u2069\ufeff"))


def _short(name: str) -> str:
    name = " ".join(name.translate(_INVISIBLE).split())
    return name if len(name) <= NAME_MAX else name[:NAME_MAX - 1] + "…"


def _text_w(cr, text: str) -> float:
    return cr.text_extents(text).x_advance + 2 * _PAD


def _pill(cr, x, y, done: str, rest: str, editable=False) -> None:
    """A hint label; the typed part is dimmed."""
    w = _text_w(cr, done + rest)
    if editable:
        cr.set_source_rgba(0.55, 0.8, 1.0, 0.97)
    else:
        cr.set_source_rgba(1.0, 0.85, 0.1, 0.97)
    cr.rectangle(x, y, w, _PILL_H)
    cr.fill()
    _outline(cr, x, y, w)
    cr.move_to(x + _PAD, y + 13)
    if done:
        cr.set_source_rgba(0.45, 0.35, 0.0, 1)
        cr.show_text(done)
    cr.set_source_rgba(0, 0, 0, 1)
    cr.show_text(rest)


def _name_tag(cr, x, y, name: str) -> None:
    """The element's text, in a lighter box next to (or under/over) its label."""
    w = _text_w(cr, name)
    cr.set_source_rgba(1.0, 1.0, 0.92, 0.95)
    cr.rectangle(x, y, w, _PILL_H)
    cr.fill()
    _outline(cr, x, y, w)
    cr.move_to(x + _PAD, y + 13)
    cr.set_source_rgba(0.15, 0.15, 0.15, 1)
    cr.show_text(name)


def _outline(cr, x, y, w) -> None:
    cr.set_source_rgba(0, 0, 0, 0.8)
    cr.set_line_width(1)
    cr.rectangle(x + 0.5, y + 0.5, w - 1, _PILL_H - 1)
    cr.stroke()


def _fit(cr, name: str, max_w: float) -> str:
    """Shorten name (with an ellipsis) so its tag fits in max_w; "" if not even
    a few characters fit."""
    while name and _text_w(cr, name) > max_w:
        name = name[:-2] + "…" if len(name) > 4 else ""
    return name


def _room(x: float, y: float, width: float, occupied: list) -> float:
    """Free width of a label-high strip starting at (x, y): up to the screen
    edge or the first occupied rect in that strip; 0 if (x, y) is covered."""
    right = width
    for rx, ry, rw in occupied:
        if ry < y + _PILL_H and ry + _PILL_H > y:  # same strip
            if rx <= x < rx + rw:
                return 0
            if rx > x:
                right = min(right, rx)
    return right - x


def _place_names(cr, pills: list, width: float, height: float) -> list:
    """Find a spot for each name: right of its label, else under it, else over
    it, without covering any label or another name. The first spot that shows
    _ENOUGH characters (or the whole name) wins, else the one that shows the
    most. Rows are done right to left, so in a run of adjacent buttons the
    last keeps the room to its right and the others take the rows above and
    below. Returns (x, y, text) per placed name."""
    occupied = [(x, y, _text_w(cr, label)) for x, y, label, _name, _b in pills]
    placed = []
    todo = sorted((p for p in pills if p[3]), key=lambda p: (p[1], -p[0]))
    # Pass 1 only puts names right of their own label, so that a name moved
    # under one label can't take the row where another label's name belongs.
    for only_right in (True, False):
        left = []
        for pill in todo:
            x, y, label, name, _b = pill
            spots = [(x + _text_w(cr, label), y)]
            if not only_right:
                spots += [(x, y + _PILL_H), (x, y - _PILL_H)]
            best = None
            for nx, ny in spots:
                if ny < 0 or ny + _PILL_H > height:
                    continue
                text = _fit(cr, name, _room(nx, ny, width, occupied) - 1)
                if text and (best is None or len(text) > len(best[2])):
                    best = (nx, ny, text)
                if len(text) >= min(len(name), _ENOUGH):  # readable: take it
                    break
            if best and (not only_right or len(best[2]) >= min(len(name), _ENOUGH)):
                occupied.append((best[0], best[1], _text_w(cr, best[2])))
                placed.append(best)
            else:
                left.append(pill)
        todo = left
    return placed


def _draw_pick(cr, width, height, st: _State):
    cr.select_font_face("monospace", 0, 1)
    cr.set_font_size(13)
    pills = []  # (x, y, label, name, box) of the labels still matching
    for b in st.boxes:
        if not b.label.startswith(st.typed):
            continue
        if st.show_boxes:
            cr.set_source_rgba(1.0, 0.85, 0.1, 0.6)
            cr.set_line_width(1)
            cr.rectangle(b.x, b.y, b.w, b.h)
            cr.stroke()
        label = b.label.upper()
        x = min(max(b.x, 0), width - _text_w(cr, label))
        y = min(max(b.y, 0), height - _PILL_H)
        name = _short(b.name) if (st.typed or st.show_names) and b.name else ""
        pills.append((x, y, label, name, b))

    for nx, ny, text in _place_names(cr, pills, width, height):
        _name_tag(cr, nx, ny, text)
    for x, y, label, _name, b in pills:
        _pill(cr, x, y, st.typed.upper(), label[len(st.typed):], b.editable)


class Overlay:
    """One overlay window. Calls on_done(Choice | None) exactly once, after the
    window is gone. Works in a one-shot app (run()) and in the daemon."""

    def __init__(self, app, output_name: str, boxes: list[Box], on_done,
                 mode: str = "pick", alphabet: str = "", show_boxes: bool = False):
        self.st = _State(boxes, mode, alphabet, show_boxes)
        self.on_done = on_done
        self.done = False
        _transparent_css()

        win = self.win = Gtk.ApplicationWindow(application=app)
        LS.init_for_window(win)
        LS.set_namespace(win, "wayhint")
        LS.set_layer(win, LS.Layer.OVERLAY)
        for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
            LS.set_anchor(win, edge, True)
        LS.set_exclusive_zone(win, -1)
        LS.set_keyboard_mode(win, LS.KeyboardMode.EXCLUSIVE)
        mon = _find_monitor(output_name)
        if mon is not None:
            LS.set_monitor(win, mon)

        self.area = Gtk.DrawingArea()
        self.area.set_draw_func(self._draw, None)
        win.set_child(self.area)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        win.add_controller(keys)
        win.present()

    def _draw(self, _a, cr, w, h, _d):
        if self.st.mode == "debug":
            _draw_debug(cr, self.st)
        else:
            _draw_pick(cr, w, h, self.st)

    def _on_key(self, _c, keyval, _keycode, state):
        st = self.st
        if st.mode == "debug":
            self.finish(None)
            return True
        name = Gdk.keyval_name(keyval) or ""
        if name == "Escape":
            self.finish(None)
        elif name == "BackSpace":
            st.typed = st.typed[:-1]
            self.area.queue_draw()
        elif name in ("Tab", "ISO_Left_Tab"):
            st.show_names = not st.show_names
            self.area.queue_draw()
        elif len(name) == 1 and name.lower() in st.alphabet:
            nxt = st.typed + name.lower()
            matches = [b for b in st.boxes if b.label.startswith(nxt)]
            if len(matches) == 1 and matches[0].label == nxt:
                if state & Gdk.ModifierType.CONTROL_MASK:
                    mode = "focus"
                elif state & Gdk.ModifierType.SHIFT_MASK:
                    mode = "secondary"
                else:
                    mode = "primary"
                self.finish(Choice(nxt, mode))
            elif matches:
                st.typed = nxt
                self.area.queue_draw()
        return True

    def finish(self, result: Choice | None) -> None:
        if self.done:
            return
        self.done = True
        self.win.destroy()
        self.on_done(result)

    def cancel(self) -> None:
        self.finish(None)


def run(output_name: str, boxes: list[Box], mode: str = "pick",
        alphabet: str = "", show_boxes: bool = False) -> Choice | None:
    """One-shot: show the overlay, block until a choice or Esc, return it."""
    app = Gtk.Application()
    result: list[Choice | None] = [None]

    def on_activate(app):
        def done(choice):
            result[0] = choice
            app.quit()

        Overlay(app, output_name, boxes, done, mode=mode, alphabet=alphabet,
                show_boxes=show_boxes)

    app.connect("activate", on_activate)
    app.run([])
    return result[0]


def show(output_name: str, boxes: list[Box]) -> None:
    """Debug mode: draw numbered boxes until any key is pressed."""
    run(output_name, boxes, mode="debug")
