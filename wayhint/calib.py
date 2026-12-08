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


def calibrate(frame_ext, win_size, output_scale: float, docs: list) -> tuple[Calibration, list[str]]:
    notes: list[str] = []
    ww, wh = win_size
    cal = Calibration()

    # 1) Margin guess from the frame: assume horizontally symmetric shadow.
    if frame_ext and ww:
        fx, fy, fw, fh = frame_ext
        cal.margin = ((fw - ww) / 2 - fx, 0.0)
        cal.source = "frame"

    # 2) Better: the first web document that spans the whole window width.
    for dx, dy, dw, dh in docs:
        if not ww:
            break
        for s in (output_scale, 1.0):
            if _close(dw / s, ww):
                cal.web_scale = s
                cal.margin = (dx / s, dy / s)
                cal.source = f"document {dw}x{dh} @ scale {s:g}"
                break
        if cal.source.startswith("document"):
            break
    else:
        if docs and ww:
            dw = docs[0][2]
            notes.append(f"web doc width {dw} doesn't match window {ww} at scale 1 or "
                         f"{output_scale:g}; web content may be misplaced")

    return cal, notes
