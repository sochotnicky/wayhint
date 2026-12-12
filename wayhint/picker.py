"""Shared pick logic for the one-shot command and the daemon.

prepare() scans the focused window and builds the overlay boxes; apply() acts on
the chosen label. Diagnostics go to `log` (a list of lines) so the daemon can
send them back to the client.
"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass, field

from . import act
from .overlay import Box
from .scan import Scan, print_header, scan


@dataclass
class Options:
    origin: tuple[float, float] | None = None
    max_nodes: int = 8000
    collection: bool = False
    alphabet: str = act.DEFAULT_ALPHABET
    boxes: bool = False
    verbose: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "Options":
        o = cls()
        for k, v in d.items():
            if hasattr(o, k):
                setattr(o, k, tuple(v) if k == "origin" and v else v)
        return o


@dataclass
class Prepared:
    scan: Scan
    labels: list[str]
    boxes: list[Box]
    log: list[str] = field(default_factory=list)


def prepare(opts: Options) -> Prepared:
    """Raises scan.ScanError if the focused window can't be read."""
    t0 = time.monotonic()
    s = scan(opts.origin, opts.max_nodes, force_collection=opts.collection)
    log: list[str] = []
    if opts.verbose:
        buf = io.StringIO()
        print_header(s, file=buf)
        log += buf.getvalue().rstrip("\n").splitlines()
        log.append(f"scan total  : {(time.monotonic() - t0) * 1000:.0f}ms")
    elif not s.origin_known:
        log.append(f"wayhint: {s.notes[-1]}")

    labels = act.make_labels(len(s.items), opts.alphabet)
    ox, oy = s.origin
    boxes = [Box(lbl, ox + it.x, oy + it.y, it.w, it.h, it.cand.editable, it.cand.name)
             for lbl, it in zip(labels, s.items)]
    return Prepared(s, labels, boxes, log)


def apply(p: Prepared, choice, opts: Options) -> str:
    """Act on the chosen label. Call once the overlay is gone."""
    item = p.scan.items[p.labels.index(choice.label)]
    what = act.activate(item.cand.node, item.cand.editable, choice.mode)
    line = f"chosen      : {choice.label} -> {item.cand.role} {item.cand.name!r}: {what}"
    if opts.verbose:
        p.log.append(line)
    return line
