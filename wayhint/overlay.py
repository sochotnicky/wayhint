"""Fullscreen transparent layer-shell overlay, in two modes:

* debug: numbered boxes, any key closes (used by `wayhint probe --show`);
* pick:  hint labels; type to narrow, Backspace to undo, Esc to cancel.
         Modifier held on the last key: Shift = context menu (right click),
         Ctrl = only focus the element.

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


def _pill(cr, x, y, done: str, rest: str, editable=False):
    text = done + rest
    ext = cr.text_extents(text)
    pad, h = 4, 18
    w = ext.x_advance + 2 * pad
    if editable:
        cr.set_source_rgba(0.55, 0.8, 1.0, 0.97)
    else:
        cr.set_source_rgba(1.0, 0.85, 0.1, 0.97)
    cr.rectangle(x, y, w, h)
    cr.fill()
    cr.set_source_rgba(0, 0, 0, 0.8)
    cr.set_line_width(1)
    cr.rectangle(x + 0.5, y + 0.5, w - 1, h - 1)
    cr.stroke()
    cr.move_to(x + pad, y + 13)
    if done:
        cr.set_source_rgba(0.45, 0.35, 0.0, 1)
        cr.show_text(done)
    cr.set_source_rgba(0, 0, 0, 1)
    cr.show_text(rest)


def _draw_pick(cr, width, height, st: _State):
    cr.select_font_face("monospace", 0, 1)
    cr.set_font_size(13)
    for b in st.boxes:
        if not b.label.startswith(st.typed):
            continue
        if st.show_boxes:
            cr.set_source_rgba(1.0, 0.85, 0.1, 0.6)
            cr.set_line_width(1)
            cr.rectangle(b.x, b.y, b.w, b.h)
            cr.stroke()
        x = min(max(b.x, 0), width - 40)
        y = min(max(b.y, 0), height - 18)
        _pill(cr, x, y, st.typed.upper(), b.label[len(st.typed):].upper(), b.editable)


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
