"""Debug overlay: a fullscreen transparent layer-shell surface drawing boxes + labels.

Requires gtk4-layer-shell, which must be LD_PRELOADed before libwayland-client
when used from Python; __main__ handles the re-exec.
"""

from __future__ import annotations

from dataclasses import dataclass

import gi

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


def _find_monitor(name: str):
    display = Gdk.Display.get_default()
    monitors = display.get_monitors()
    for i in range(monitors.get_n_items()):
        m = monitors.get_item(i)
        if m.get_connector() == name:
            return m
    return None


def _transparent_css():
    css = "window, window.background { background: transparent; }"
    provider = Gtk.CssProvider()
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(css)
    else:
        provider.load_from_data(css.encode(), -1)
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def _draw(_area, cr, _w, _h, boxes: list[Box]):
    cr.select_font_face("monospace", 0, 1)  # normal slant, bold
    cr.set_font_size(12)
    for b in boxes:
        # outline
        if b.editable:
            cr.set_source_rgba(0.2, 0.6, 1.0, 0.9)
        else:
            cr.set_source_rgba(1.0, 0.3, 0.3, 0.9)
        cr.set_line_width(1.5)
        cr.rectangle(b.x, b.y, b.w, b.h)
        cr.stroke()
        # label
        ext = cr.text_extents(b.label)
        pad = 3
        lw, lh = ext.width + 2 * pad, 16
        cr.set_source_rgba(1.0, 0.85, 0.1, 0.95)
        cr.rectangle(b.x, b.y, lw, lh)
        cr.fill()
        cr.set_source_rgba(0, 0, 0, 1)
        cr.move_to(b.x + pad - ext.x_bearing, b.y + 12)
        cr.show_text(b.label)


def show(output_name: str, boxes: list[Box]) -> None:
    """Block until any key is pressed."""
    app = Gtk.Application()

    def on_activate(app):
        _transparent_css()
        win = Gtk.ApplicationWindow(application=app)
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

        area = Gtk.DrawingArea()
        area.set_draw_func(_draw, boxes)
        win.set_child(area)

        keys = Gtk.EventControllerKey()

        def on_key(_c, _keyval, _keycode, _state):
            app.quit()
            return True

        keys.connect("key-pressed", on_key)
        win.add_controller(keys)
        win.present()

    app.connect("activate", on_activate)
    app.run([])
