"""Map raw AT-SPI WINDOW extents to window-local logical px (origin = visual window corner).

Observed with Electron on niri (output scale 1.5):
  * native (non-web) nodes: logical px, relative to the *surface*, which includes a
    client-side shadow margin (frame 1720x1441 vs niri window 1688x1399);
  * web-document nodes: physical px (x output scale), same surface-relative origin.
The top-level web document covers the whole visual window, so it gives us both the
scale and the shadow margin.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Calibration:
    web_scale: float = 1.0
    margin: tuple[float, float] = (0.0, 0.0)  # surface -> visual window offset, logical px
    source: str = "none"

    def to_window(self, x, y, w, h, in_web: bool):
        s = self.web_scale if in_web else 1.0
        return (x / s - self.margin[0], y / s - self.margin[1], w / s, h / s)


def _close(a: float, b: float, tol: float = 0.03) -> bool:
    return b != 0 and abs(a / b - 1.0) <= tol


def calibrate(frame_ext, win_size, output_scale: float, docs: list,
              chromium: bool = True) -> tuple[Calibration, list[str]]:
    """Find the web-content scale and the surface -> visual window margin.

    Scale: a web document as wide as the window at the output scale means web
    nodes report physical px (Chromium/Electron).
    Margin: from that document only if it also fills the window's height (it
    then starts at the visual corner, as in Mattermost). Apps with native chrome
    above the web view (Slack's menu bar) don't, so the margin then comes from
    the frame: its extra width/height over the niri window, split evenly, plus
    the frame's own position (Firefox reports its frame at e.g. (26, 23)).
    Only Chromium apps report web content in physical px, so only they need the
    document checks.
    """
    notes: list[str] = []
    ww, wh = win_size
    cal = Calibration()

    if frame_ext and ww:
        fx, fy, fw, fh = frame_ext
        cal.margin = (fx + (fw - ww) / 2, fy + (fh - wh) / 2)
        cal.source = "frame"

    if not (chromium and docs and ww):
        return cal, notes

    for dx, dy, dw, dh in docs:
        for s in (output_scale, 1.0):
            if _close(dw / s, ww):
                cal.web_scale = s
                if _close(dh / s, wh):
                    cal.margin = (dx / s, dy / s)
                    cal.source = f"document {dw}x{dh} @ scale {s:g}"
                else:
                    cal.source = f"frame; web scale {s:g} from document {dw}x{dh}"
                return cal, notes

    notes.append(f"web doc width {docs[0][2]} doesn't match window {ww} at scale 1 or "
                 f"{output_scale:g}; web content may be misplaced")
    return cal, notes
