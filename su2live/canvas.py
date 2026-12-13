"""Braille-cell plotting on a terminal.

A terminal cell can hold one braille glyph, which is a 4x2 grid of dots, so a
canvas of W x H characters gives 2W x 4H addressable points. That is enough
resolution for residual curves without any graphics library.
"""

from __future__ import annotations

import math

# Dot bit values for a braille cell, indexed [row][col] over 4 rows x 2 cols.
BRAILLE = [
    [0x01, 0x08],
    [0x02, 0x10],
    [0x04, 0x20],
    [0x40, 0x80],
]

BRAILLE_BASE = 0x2800

# ANSI colours cycled through for successive series.
COLORS = [
    "\033[38;5;51m",  # cyan
    "\033[38;5;214m",  # orange
    "\033[38;5;46m",  # green
    "\033[38;5;177m",  # violet
    "\033[38;5;203m",  # red
    "\033[38;5;227m",  # yellow
]
RESET = "\033[0m"
DIM = "\033[2m"
BOLD = "\033[1m"


class Canvas:
    """A braille drawing surface of `width` x `height` terminal cells."""

    def __init__(self, width: int, height: int):
        self.width = max(1, width)
        self.height = max(1, height)
        self.dots_w = self.width * 2
        self.dots_h = self.height * 4
        # each cell holds [dot bitmask, index of last series to touch it]
        self.cells = [[[0, -1] for _ in range(self.width)] for _ in range(self.height)]

    def set(self, dx: int, dy: int, series: int = 0) -> None:
        if not (0 <= dx < self.dots_w and 0 <= dy < self.dots_h):
            return
        cy, cx = dy // 4, dx // 2
        self.cells[cy][cx][0] |= BRAILLE[dy % 4][dx % 2]
        self.cells[cy][cx][1] = series

    def vline(self, dx: int, dy0: int, dy1: int, series: int = 0) -> None:
        """Vertical run of dots, used to join consecutive samples."""
        if dy0 > dy1:
            dy0, dy1 = dy1, dy0
        for dy in range(dy0, dy1 + 1):
            self.set(dx, dy, series)

    def rows(self) -> list[list[tuple[str, int]]]:
        out = []
        for row in self.cells:
            out.append(
                [(chr(BRAILLE_BASE + mask) if mask else " ", si) for mask, si in row]
            )
        return out


def nice_bounds(lo: float, hi: float, pad_frac: float = 0.05):
    """Pad a range slightly and guard against a zero-width span."""
    if not math.isfinite(lo) or not math.isfinite(hi):
        return 0.0, 1.0
    if hi - lo < 1e-12:
        hi = lo + 1.0
    pad = (hi - lo) * pad_frac
    return lo - pad, hi + pad


def plot_series(series, width, height, ylim=None, ids=None, xmax=None):
    """Draw named y-series onto a canvas.

    series: sequence of (label, values). All share an implicit x index.
    ylim:   optional (lo, hi) to pin the vertical range.
    ids:    optional colour index per series (default: its position).
    xmax:   optional last x index of the shared axis; a series shorter than
            ``xmax + 1`` stops where it ends instead of stretching to the width.
    Returns (canvas, ymin, ymax).
    """
    canvas = Canvas(width, height)

    finite = [v for _, ys in series for v in ys if math.isfinite(v)]
    if not finite:
        return canvas, 0.0, 1.0

    if ylim is not None:
        ymin, ymax = ylim
    else:
        ymin, ymax = nice_bounds(min(finite), max(finite))
    span = ymax - ymin or 1.0

    for si, (_, ys) in enumerate(series):
        n = len(ys)
        if n == 0:
            continue
        prev = None
        color = si if ids is None else ids[si]
        last = (n - 1) if xmax is None else max(xmax, n - 1)
        for dx in range(canvas.dots_w):
            pos = dx * last / max(canvas.dots_w - 1, 1)
            if pos > n - 1:
                break
            y = ys[round(pos)]
            if not math.isfinite(y):
                prev = None
                continue
            frac = (y - ymin) / span
            dy = round((1.0 - frac) * (canvas.dots_h - 1))
            dy = max(0, min(canvas.dots_h - 1, dy))
            if prev is not None and abs(dy - prev) > 1:
                canvas.vline(dx, prev, dy, color)
            else:
                canvas.set(dx, dy, color)
            prev = dy

    return canvas, ymin, ymax


def frame(
    series,
    x_values,
    width,
    height,
    title="",
    ylim=None,
    annotations=(),
    ids=None,
    xmax=None,
    legend_width=None,
):
    """Compose a full plot into a list of printable lines.

    ``ids`` and ``xmax`` go to :func:`plot_series`; ``legend_width`` cuts the
    legend to that many characters, ending with ``+N more``.
    """
    canvas, ymin, ymax = plot_series(series, width, height, ylim, ids, xmax)
    labw = 9
    lines = []

    if title:
        lines.append(f"{DIM}{title}{RESET}")

    rows = canvas.rows()
    mid = len(rows) // 2
    # Enough decimals that the three labels differ: two more than the span's order.
    span = ymax - ymin
    places = 2 if span <= 0 else max(2, min(6, 2 - math.floor(math.log10(span))))
    for i, row in enumerate(rows):
        if i == 0:
            lab = f"{ymax:8.{places}f} "
        elif i == len(rows) - 1:
            lab = f"{ymin:8.{places}f} "
        elif i == mid:
            lab = f"{(ymin + ymax) / 2:8.{places}f} "
        else:
            lab = " " * labw
        body = "".join(
            (COLORS[si % len(COLORS)] + ch + RESET) if si >= 0 else ch for ch, si in row
        )
        lines.append(f"{DIM}{lab}{RESET}\u2502{body}")

    lines.append(" " * labw + "\u2514" + "\u2500" * canvas.width)

    lo = x_values[0] if x_values else 0
    hi = x_values[-1] if x_values else 0
    axis = str(lo)
    gap = max(1, canvas.width - len(axis) - len(str(hi)))
    axis += " " * gap + str(hi)
    lines.append(" " * (labw + 1) + f"{DIM}{axis[: canvas.width]}{RESET}")

    colors = list(range(len(series))) if ids is None else list(ids)
    entries = [
        (
            f"{COLORS[colors[i] % len(COLORS)]}\u2588{RESET} {lab} {ys[-1]:+.5g}",
            len(lab) + 12,
        )
        for i, (lab, ys) in enumerate(series)
        if ys
    ]
    shown, used = [], 0
    for index, (text, size) in enumerate(entries):
        if legend_width is not None and used + size > legend_width - 10 and index > 0:
            shown.append(f"+{len(entries) - index} more")
            break
        shown.append(text)
        used += size + 2
    lines.append(" " * (labw + 1) + "  ".join(shown))

    for note in annotations:
        lines.append(" " * (labw + 1) + note)

    return lines
