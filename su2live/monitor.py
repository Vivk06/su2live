"""Live view of a run's SU2 histories: discovery, incremental reading and rendering.

Scope: turns the histories of one run directory (running or finished) into
series for the terminal canvas in :mod:`su2live.canvas`.
``su2live`` is the command line over this module.

Discovery (:func:`discover`) picks the first origin that has any history:

| Origin | Files under ``<run_dir>`` |
| --- | --- |
| live | ``su2_workdir/history_<point>.csv`` (primal), ``su2_workdir/history_adj_<point>.csv`` (adjoint) |
| final | ``final/<point>/primal_history.csv``, ``final/<point>/adjoint_<functional>_history.csv`` |
| evaluation | ``evaluations/<newest snapshot>/primal_<point>/history.csv`` and ``adjoint_<functional>_<point>/history.csv`` |

A :class:`Follower` reads one file incrementally and starts again from
nothing when the file shrinks, its inode changes or its header changes, which
is what a new solve of the same point does.

:func:`build_frame` composes the whole screen of ``run/watch.py follow``: a
header, the status board (one row per history, primal rows first), the chart
panels and the last events from ``logs/points/*.jsonl``, cut to the terminal
size. Panels are grouped by quantity or by point (:class:`View`). By quantity
the frame has a PRIMAL section and an ADJOINT section under their own heading
lines, each with its own quantity panels and every point overlaid
(:func:`primal_panels`, :func:`adjoint_panels`). The quantities of a stage are
columns of its histories: the stage defaults (:data:`_DEFAULTS`) or the
columns the user names (case-insensitive; ``residuals`` is every ``rms[...]``
column of the stage in one panel). :data:`_MEANINGS` holds the one-line meaning
of each common column, shown by :func:`columns_report`.
"""

import glob
import json
import math
import os
import re
import shutil
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime

from . import analysis, canvas
from .history import parse_history_row, split_header

__all__ = [
    "Follower",
    "RunInfo",
    "Source",
    "View",
    "adjoint_panels",
    "build_frame",
    "columns_report",
    "discover",
    "missing_columns",
    "point_records",
    "primal_panels",
    "quantities",
    "read_header",
    "render_panels",
    "run_info",
    "stage_specs",
    "status_lines",
    "terminal_size",
    "write_png",
]

PRIMAL = "primal"
ADJOINT = "adjoint"
_RESIDUAL_PREFIX = "rms["
RESIDUALS = "residuals"

#: Columns drawn per stage after the first residual of the stage, when present.
_DEFAULTS = {PRIMAL: ("CL", "CD", "CMz"), ADJOINT: ("Sens_AoA", "LinSolRes")}

#: One-line meaning per SU2 history column (key lower case); add a metric with one row.
_MEANINGS = {
    "time_iter": "physical time step counter",
    "outer_iter": "outer iteration counter",
    "inner_iter": "iteration counter (the x axis of the panels)",
    "rms[rho]": "log10 RMS residual of density (continuity)",
    "rms[rhou]": "log10 RMS residual of x-momentum",
    "rms[rhov]": "log10 RMS residual of y-momentum",
    "rms[rhow]": "log10 RMS residual of z-momentum (3D)",
    "rms[rhoe]": "log10 RMS residual of total energy",
    "rms[nu]": "log10 RMS residual of the Spalart-Allmaras working variable",
    "rms[k]": "log10 RMS residual of turbulent kinetic energy",
    "rms[w]": "log10 RMS residual of specific dissipation",
    "rms[a_rho]": "log10 RMS adjoint residual of density",
    "rms[a_rhou]": "log10 RMS adjoint residual of x-momentum",
    "rms[a_rhov]": "log10 RMS adjoint residual of y-momentum",
    "rms[a_rhow]": "log10 RMS adjoint residual of z-momentum (3D)",
    "rms[a_e]": "log10 RMS adjoint residual of total energy",
    "rms[a_nu]": "log10 RMS adjoint residual of the Spalart-Allmaras variable",
    "cl": "lift coefficient",
    "cd": "drag coefficient",
    "cmz": "pitching-moment coefficient about z (2D moment)",
    "cmx": "moment coefficient about x (3D)",
    "cmy": "moment coefficient about y (3D pitching moment)",
    "ceff": "lift-to-drag ratio CL/CD",
    "aoa": "angle of attack in degrees",
    "csf": "side-force coefficient (3D)",
    "sens_aoa": "sensitivity of the functional to the angle of attack",
    "linsoliter": "linear-solver iterations of the adjoint step",
    "linsolres": "linear-solver residual of the adjoint step",
}


@dataclass(frozen=True)
class Source:
    """One history file of one point: ``stage`` is ``primal`` or ``adjoint``."""

    point: str
    stage: str
    path: str
    origin: str
    label: str = ""


def _live(run_dir):
    work = os.path.join(run_dir, "su2_workdir")
    found = []
    for path in sorted(glob.glob(os.path.join(work, "history_*.csv"))):
        stem = os.path.basename(path)[len("history_") : -len(".csv")]
        if stem.startswith("adj_"):
            found.append(Source(stem[len("adj_") :], ADJOINT, path, "live"))
        else:
            found.append(Source(stem, PRIMAL, path, "live"))
    return found


def _final(run_dir):
    found = []
    for path in sorted(glob.glob(os.path.join(run_dir, "final", "*", "*history.csv"))):
        point = os.path.basename(os.path.dirname(path))
        name = os.path.basename(path)
        if name == "primal_history.csv":
            found.append(Source(point, PRIMAL, path, "final"))
        elif name.startswith("adjoint_"):
            functional = name[len("adjoint_") : -len("_history.csv")]
            found.append(Source(point, ADJOINT, path, "final", functional))
    return found


def _snapshot_dirs(run_dir):
    root = os.path.join(run_dir, "evaluations")
    names = [os.path.join(root, "baseline"), os.path.join(root, "final")]
    for group in ("calls", "iterations"):
        names += sorted(glob.glob(os.path.join(root, group, "*")))
    return [n for n in names if os.path.isdir(n)]


def _evaluation(run_dir, points):
    snapshots = _snapshot_dirs(run_dir)
    if not snapshots:
        return []
    newest = max(snapshots, key=os.path.getmtime)
    found = []
    for path in sorted(glob.glob(os.path.join(newest, "*", "history.csv"))):
        stage_name = os.path.basename(os.path.dirname(path))
        stage = PRIMAL if stage_name.startswith(PRIMAL) else ADJOINT
        point = next((p for p in points if stage_name.endswith(f"_{p}")), stage_name)
        label = (
            stage_name[len("adjoint_") : -len(point) - 1]
            if stage == ADJOINT and point != stage_name
            else ""
        )
        found.append(Source(point, stage, path, "evaluation", label))
    return found


def _generic(run_dir):
    """History files in a plain SU2 work directory."""
    found = []
    for path in sorted(glob.glob(os.path.join(run_dir, "*history*.csv"))):
        stem = os.path.basename(path)[:-4]
        stage = ADJOINT if "adj" in stem.lower() else PRIMAL
        point = stem.removeprefix("history_").removeprefix("adj_") or os.path.basename(
            run_dir
        )
        found.append(Source(point, stage, path, "generic"))
    return found


def discover(run_dir):
    """The history files of ``run_dir`` as :class:`Source` entries (live, else final, else evaluation)."""
    points = sorted(point_records(run_dir))
    return (
        _live(run_dir)
        or _final(run_dir)
        or _evaluation(run_dir, points)
        or _generic(run_dir)
    )


def point_records(run_dir):
    """``{point: [record]}`` from ``logs/points/<point>.jsonl``; unreadable lines are skipped."""
    records = {}
    for path in sorted(glob.glob(os.path.join(run_dir, "logs", "points", "*.jsonl"))):
        rows = []
        try:
            with open(path, encoding="utf-8") as stream:
                for line in stream:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            continue
        records[os.path.basename(path)[: -len(".jsonl")]] = rows
    return records


def _last_record(records, source):
    rows = records.get(source.point, [])
    same = [r for r in rows if r.get("kind") == source.stage]
    return (same or rows or [None])[-1]


def _title(source, records):
    record = _last_record(records, source)
    parts = [source.point, source.stage + (f" {source.label}" if source.label else "")]
    if record:
        if record.get("label"):
            parts.append(str(record["label"]))
        if record.get("call") is not None:
            parts.append(f"call {record['call']}")
    else:
        parts.append(os.path.basename(source.path))
    return " | ".join(parts)


def _floor(source, records, floors=None):
    """The floor of the last solve record of the history, else the run configuration's."""
    record = _last_record(records, source)
    if (
        record
        and record.get("kind") == source.stage
        and record.get("floor") is not None
    ):
        return record["floor"]
    return (floors or {}).get(source.stage)


@dataclass(frozen=True)
class RunInfo:
    """What the header and the floor fallback read from ``run.toml``: id, task, start time and floors."""

    run_id: str
    task: str = ""
    started: float | None = None
    floors: dict = field(default_factory=dict)


def run_info(run_dir):
    """The :class:`RunInfo` of ``run_dir``; fields are empty where ``run.toml`` is missing or unreadable.

    ``floors`` maps ``primal`` and ``adjoint`` to ``conv_residual_minval`` of the
    ``[solver.primal]`` and ``[solver.adjoint]`` tables.
    """
    path = os.path.join(run_dir, "run.toml")
    run_id = os.path.basename(os.path.normpath(run_dir))
    try:
        with open(path, "rb") as stream:
            config = tomllib.load(stream)
        started = os.path.getmtime(path)
    except (OSError, tomllib.TOMLDecodeError):
        return RunInfo(run_id)
    solver = config.get("solver", {})
    floors = {
        stage: float(solver[stage]["conv_residual_minval"])
        for stage in (PRIMAL, ADJOINT)
        if isinstance(solver.get(stage), dict)
        and "conv_residual_minval" in solver[stage]
    }
    return RunInfo(
        config.get("output", {}).get("run_id", run_id),
        config.get("execution", {}).get("task", ""),
        started,
        floors,
    )


class Follower:
    """Incremental reader of one history CSV that resets when a new solve starts.

    ``poll`` returns True when the data changed. The data restart (``resets``
    counts them) when the file shrinks below the bytes already read, its inode
    changes, or its header line differs. Only newline-terminated lines are
    read, so a line the solver is writing is taken once it is complete.
    """

    def __init__(self, source):
        self.source = source
        self.resets = 0
        self._clear()

    def _clear(self):
        self.names = []
        self.columns = {}
        self._offset = 0
        self._inode = None
        self._header = None
        self.mtime = None
        self._mark = None
        self._latest = None

    def _reset(self):
        self.resets += 1
        self._clear()

    def poll(self):
        """Read what the file gained since the last poll."""
        path = self.source.path
        try:
            stat = os.stat(path)
            self.mtime = stat.st_mtime
            with open(path, "rb") as stream:
                first = stream.readline()
                if first.endswith(b"\n"):
                    header = first.decode(errors="replace").strip()
                else:
                    header = None
                if self._header is not None and (
                    stat.st_ino != self._inode
                    or stat.st_size < self._offset
                    or header != self._header
                ):
                    self._reset()
                if header is None:
                    return False
                if self._header is None:
                    self._header, self._inode = header, stat.st_ino
                    self.names = split_header(header)
                    self.columns = {name: [] for name in self.names}
                    self._offset = len(first)
                stream.seek(self._offset)
                chunk = stream.read()
        except OSError:
            return False
        end = chunk.rfind(b"\n") + 1
        if end == 0:
            return False
        self._offset += end
        for line in chunk[:end].decode(errors="replace").splitlines():
            if line.strip():
                if line.strip() == self._header:
                    self.resets += 1
                    self.names = split_header(line)
                    self.columns = {name: [] for name in self.names}
                    self._mark = None
                    self._latest = None
                    continue
                row = parse_history_row(self.names, line)
                for name in self.names:
                    self.columns[name].append(row.get(name, float("nan")))
        now = time.time()
        self._latest = (now, self.count)
        if self._mark is None:
            self._mark = self._latest
        return True

    @property
    def seconds_per_iteration(self):
        """Wall seconds per iteration between the first and last read of this solve, None until it grew."""
        if self._mark is None or self._latest is None:
            return None
        dt, di = self._latest[0] - self._mark[0], self._latest[1] - self._mark[1]
        return dt / di if di > 0 and dt > 0 else None

    @property
    def watched_seconds(self):
        """Seconds since this viewer first read the solve (a lower bound of its elapsed time)."""
        return None if self._mark is None else time.time() - self._mark[0]

    @property
    def count(self):
        """Number of data rows read."""
        return len(next(iter(self.columns.values()), []))


def describe_column(name):
    """The one-line meaning of the history column ``name`` ("" when it is not in :data:`_MEANINGS`)."""
    return _MEANINGS.get(name.lower(), "")


def _lookup(names, token):
    """The name in ``names`` that equals ``token`` ignoring case, else None."""
    return next((n for n in names if n.lower() == token.lower()), None)


def _first_residual_name(names):
    return next((n for n in names if n.startswith(_RESIDUAL_PREFIX)), None)


def default_columns(stage, names):
    """The default columns of ``stage`` that exist in ``names``: its first residual, then :data:`_DEFAULTS`."""
    first = _first_residual_name(names)
    found = [_lookup(names, c) for c in _DEFAULTS[stage]]
    return ([first] if first else []) + [c for c in found if c]


def stage_specs(stage, names, requested=None):
    """Panels of one history as ``[(title, key)]``: ``key`` is a column name or :data:`RESIDUALS`.

    ``requested`` replaces the stage defaults; a token that matches no column is skipped.
    """
    tokens = requested or default_columns(stage, names)
    specs = []
    for token in tokens:
        if token.lower() == RESIDUALS:
            spec = (RESIDUALS, RESIDUALS) if _first_residual_name(names) else None
        else:
            match = _lookup(names, token)
            spec = (match, match) if match else None
        if spec and spec not in specs:
            specs.append(spec)
    return specs


def _stage_names(followers, stage):
    """Column names found in the histories of ``stage``, in header order without repeats."""
    names = []
    for f in followers:
        if f.source.stage == stage:
            names += [n for n in f.names if n not in names]
    return names


def missing_columns(followers, stage, requested):
    """``(missing, available)`` for the ``requested`` tokens of ``stage``; ``available`` is empty before any header is read."""
    names = _stage_names(followers, stage)
    if not names:
        return [], []
    missing = [
        t for t in requested or [] if t.lower() != RESIDUALS and not _lookup(names, t)
    ]
    if RESIDUALS in [t.lower() for t in requested or []] and not _first_residual_name(
        names
    ):
        missing.append(RESIDUALS)
    return missing, names


def _series_columns(follower, key):
    """The columns of ``follower`` that panel ``key`` draws."""
    if key == RESIDUALS:
        return [n for n in follower.names if n.startswith(_RESIDUAL_PREFIX)]
    return [key] if key in follower.names else []


def _first_residual(follower):
    for name in follower.names:
        if name.startswith(_RESIDUAL_PREFIX):
            return name
    return None


def _diagnosis(follower, floor):
    name = _first_residual(follower)
    if name is None:
        return None
    values = follower.columns[name]
    return analysis.analyse(list(range(len(values))), values, target=floor)


_ANSI = re.compile(r"\033\[[0-9;?]*[A-Za-z]")
_RED = "\033[38;5;203m"
_DIM = "\033[2m"
_BOLD = "\033[1m"
_RESET = "\033[0m"
_SPARK = "▁▂▃▄▅▆▇█"
_WIDE = 160
_KEYS = "space pause  f quantity  p point  a primal/adjoint/both  w window  q quit"


def _visible(text):
    return len(_ANSI.sub("", text))


def clip(text, width):
    """``text`` cut to ``width`` visible characters; escape codes are kept and closed."""
    if _visible(text) <= width:
        return text
    out, seen, index = [], 0, 0
    for match in _ANSI.finditer(text):
        take = min(match.start() - index, width - seen)
        out.append(text[index : index + take])
        seen += take
        if seen >= width:
            break
        out.append(match.group())
        index = match.end()
    else:
        out.append(text[index : index + width - seen])
    return "".join(out) + _RESET


def _pad(text, width):
    return text + " " * max(0, width - _visible(text))


def _sparkline(values, width):
    """One line of block glyphs over the whole of ``values`` (``width`` bins of their mean)."""
    finite = [v for v in values if math.isfinite(v)]
    if not finite or width < 1:
        return ""
    lo, hi = min(finite), max(finite)
    bins = min(width, len(values))
    out = []
    for b in range(bins):
        chunk = [
            v
            for v in values[
                b * len(values) // bins : max(
                    b * len(values) // bins + 1, (b + 1) * len(values) // bins
                )
            ]
            if math.isfinite(v)
        ]
        if not chunk:
            out.append(" ")
            continue
        level = sum(chunk) / len(chunk)
        out.append(
            _SPARK[0]
            if hi - lo < 1e-12
            else _SPARK[min(7, int((level - lo) / (hi - lo) * 8))]
        )
    return "".join(out)


def _series_label(source):
    return source.point + (f" adj {source.label}" if source.stage == ADJOINT else "")


def _tail(values, window):
    return values[-window:] if window else values


@dataclass(frozen=True)
class Quantity:
    """One chart panel: the column ``key`` (or :data:`RESIDUALS`) of ``stage``, drawn for every ``member`` history."""

    stage: str
    title: str
    key: str
    members: tuple


def _stage_panels(stage, followers, requested):
    """The :class:`Quantity` panels of one stage over its histories that have data."""
    of_stage = [f for f in followers if f.names and f.source.stage == stage]
    names = _stage_names(of_stage, stage)
    out = []
    for title, key in stage_specs(stage, names, requested):
        members = tuple(f for f in of_stage if _series_columns(f, key))
        if members:
            out.append(Quantity(stage, title, key, members))
    return out


def primal_panels(followers, requested=None):
    """The primal quantity panels: the first residual, ``CL``, ``CD`` and ``CMz`` unless ``requested`` names others."""
    return _stage_panels(PRIMAL, followers, requested)


def adjoint_panels(followers, requested=None):
    """The adjoint quantity panels: the first adjoint residual, ``Sens_AoA`` and ``LinSolRes`` unless ``requested`` names others."""
    return _stage_panels(ADJOINT, followers, requested)


def _chosen(followers, view):
    return [
        f
        for f in followers
        if (view.stage is None or f.source.stage == view.stage)
        and (view.point is None or f.source.point == view.point)
    ]


def quantities(followers, view):
    """All quantity panels of the stages and point ``view`` shows, primal first."""
    chosen = _chosen(followers, view)
    return primal_panels(chosen, view.columns.get(PRIMAL)) + adjoint_panels(
        chosen, view.columns.get(ADJOINT)
    )


def _is_residual(key):
    return key == RESIDUALS or key.startswith(_RESIDUAL_PREFIX)


def _quantity_panel(quantity, ids, width, height, window):
    """Lines of one quantity panel: every member history as its own coloured series."""
    # Every history is drawn at its own iteration numbers on one shared axis:
    # the window is the last ``window`` iterations of the longest history, and a
    # history that ended before the window opens is named in the title instead.
    members = quantity.members
    total = max(f.count for f in members)
    first = max(0, total - window) if window else 0
    longest = total - first
    drawn = [f for f in members if f.count > first]
    ended = [
        f"{_series_label(f.source)} ended at {f.count}"
        for f in members
        if f.count <= first
    ]
    series, colors = [], []
    for f in drawn:
        for column in _series_columns(f, quantity.key):
            label = _series_label(f.source) + (
                f" {column}" if quantity.key == RESIDUALS else ""
            )
            series.append((label, f.columns[column][first:]))
            colors.append(len(colors) if quantity.key == RESIDUALS else ids[id(f)])
    head = (
        f"{quantity.title} | last {longest} of {total} iterations"
        if first
        else f"{quantity.title} | {total} iterations"
    )
    if ended:
        head += " (" + ", ".join(ended) + ")"
    lines = canvas.frame(
        series,
        [first, first + longest - 1],
        max(10, width - 12),
        height,
        title=head,
        ids=colors,
        xmax=longest - 1,
        legend_width=width,
    )
    if _is_residual(quantity.key):
        longest_member = max(members, key=lambda f: f.count)
        column = _series_columns(longest_member, quantity.key)[0]
        lines.insert(
            1,
            "  "
            + _DIM
            + "full history "
            + _RESET
            + _sparkline(longest_member.columns[column], max(10, width - 20)),
        )
    return lines


def _overhead(key):
    return 5 + (1 if _is_residual(key) else 0)


def _grid(panels, width, wide):
    """Panels (lists of lines) laid out one per row, or two per row on a wide terminal."""
    if not wide or len(panels) < 2:
        return [line for panel in panels for line in panel]
    half = width // 2
    lines = []
    for i in range(0, len(panels), 2):
        left = panels[i]
        right = panels[i + 1] if i + 1 < len(panels) else []
        for row in range(max(len(left), len(right))):
            a = clip(left[row], half - 1) if row < len(left) else ""
            b = clip(right[row], half - 1) if row < len(right) else ""
            lines.append(_pad(a, half) + b)
    return lines


@dataclass
class View:
    """What ``follow`` shows: grouping, window, and the isolation chosen with the keys.

    ``by`` is ``quantity`` or ``point``; ``columns`` maps a stage to the column
    names the user chose (a missing stage uses its defaults); ``focus`` is an
    index into :func:`quantities` (``-1`` all); ``point`` isolates one point
    (None all); ``stage`` is
    ``primal``, ``adjoint`` or None (all); ``window`` is the number of last
    iterations drawn, 0 for the full history; ``paused`` freezes the frame.
    """

    by: str = "quantity"
    columns: dict = field(default_factory=dict)
    focus: int = -1
    point: str | None = None
    stage: str | None = None
    window: int = 5000
    window_on: bool = True
    paused: bool = False

    def cycle_focus(self, count):
        self.focus = -1 if self.focus + 1 >= count else self.focus + 1

    def cycle_point(self, points):
        order = [None] + list(points)
        self.point = (
            order[(order.index(self.point) + 1) % len(order)]
            if self.point in order
            else None
        )

    def cycle_stage(self, stages=(PRIMAL, ADJOINT)):
        """Next of: both stages, then each stage in ``stages`` (the stages that have data)."""
        order = [None] + (list(stages) if len(stages) > 1 else [])
        self.stage = (
            order[(order.index(self.stage) + 1) % len(order)]
            if self.stage in order
            else None
        )

    @property
    def effective_window(self):
        return self.window if self.window_on else 0


def _fmt_duration(seconds):
    if seconds is None:
        return "-"
    seconds = int(seconds)
    if seconds < 3600:
        return f"{seconds // 60}:{seconds % 60:02d}"
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def _run_state(run_dir):
    try:
        with open(os.path.join(run_dir, "STATUS"), encoding="utf-8") as stream:
            return stream.readline().strip()
    except OSError:
        return ""


def _events(records):
    """``[(time, text)]`` of finished solves and attempt starts from the point records, oldest first."""
    events = []
    for point, rows in records.items():
        clock = {}
        for row in rows:
            attempt = row.get("attempt")
            try:
                start = datetime.fromisoformat(attempt).timestamp()
            except (TypeError, ValueError):
                continue
            if attempt not in clock:
                clock[attempt] = start
                events.append((start, f"{point} started"))
            clock[attempt] += row.get("elapsed_s") or 0.0
            what = f"{point} {row.get('kind', '')} {row.get('label') or ''}".rstrip()
            if row.get("status") == "FAILED":
                events.append((clock[attempt], f"{what} FAILED"))
            elif row.get("cap"):
                events.append((clock[attempt], f"{what} hit the iteration cap"))
            else:
                events.append((clock[attempt], f"{what} reached the floor"))
    return sorted(events)


def _event_line(records, width):
    events = _events(records)[-3:]
    if not events:
        return f"{_DIM}events: none recorded{_RESET}"
    text = "  |  ".join(
        f"{datetime.fromtimestamp(t):%H:%M:%S} {name}" for t, name in events
    )
    return f"{_DIM}events: {_RESET}{text}"


def _row_state(row, running):
    """``(state, failed)`` of a status row from its last solve record and whether it is still being written."""
    record = row.record
    if running:
        return "running", False
    if record and record.get("kind") == row.kind:
        if record.get("status") == "FAILED":
            return "FAILED", True
        return ("cap" if record.get("cap") else "done"), False
    return "", False


@dataclass
class _Row:
    """One line of the status table."""

    point: str
    stage: str
    iterations: int
    residual: float | None
    floor: float | None
    diagnosis: object = None
    kind: str = ""
    record: dict | None = None
    seconds_per_iteration: float | None = None
    elapsed: float | None = None
    live: bool = False


def _rows(followers, records, floors=None, run_live=False, now=None):
    now = now or time.time()
    rows = []
    for follower in followers:
        name = _first_residual(follower)
        last = follower.columns[name][-1] if name and follower.count else None
        floor = _floor(follower.source, records, floors)
        record = _last_record(records, follower.source)
        fresh = follower.mtime is not None and now - follower.mtime < 90
        live = run_live and fresh and follower.source.origin == "live"
        elapsed = (
            follower.watched_seconds
            if live
            else (record or {}).get("elapsed_s")
            if record
            else None
        )
        rows.append(
            _Row(
                follower.source.point,
                follower.source.stage
                + (f" {follower.source.label}" if follower.source.label else ""),
                follower.count,
                last,
                floor,
                _diagnosis(follower, floor) if follower.count else None,
                follower.source.stage,
                record,
                follower.seconds_per_iteration,
                elapsed,
                live,
            )
        )
    return rows


def _row_cells(row):
    residual = "-" if row.residual is None else f"{row.residual:.2f}"
    floor = "-" if row.floor is None else f"{row.floor:g}"
    diagnosis = row.diagnosis
    rate = f"{diagnosis.rate:+.2f}" if diagnosis is not None and diagnosis.rate else "-"
    eta = "-"
    if diagnosis is not None and diagnosis.eta is not None:
        eta = (
            analysis.fmt_eta_seconds(diagnosis.eta, row.seconds_per_iteration)
            if row.seconds_per_iteration
            else f"{diagnosis.eta:,} it"
        )
        eta = eta or "-"
    elapsed = _fmt_duration(row.elapsed)
    if row.live and row.elapsed is not None:
        elapsed = ">" + elapsed
    state, failed = _row_state(row, row.live)
    if diagnosis is None:
        text = "no data"
    else:
        text = diagnosis.status + (f" ({diagnosis.note})" if diagnosis.note else "")
    if failed and row.record.get("error"):
        text = str(row.record["error"])
    return [
        row.point,
        row.stage,
        str(row.iterations),
        residual,
        floor,
        rate,
        eta,
        elapsed,
        state,
        text,
    ], failed


_HEAD = [
    "point",
    "history",
    "iters",
    "residual",
    "floor",
    "dec/1k",
    "eta",
    "elapsed",
    "state",
    "diagnosis",
]
_RIGHT = {2, 3, 4, 5, 6, 7}


def _table(rows, width=None, color=False):
    """Aligned table lines: column widths follow the longest cell, the last column is clipped to ``width``."""
    cells = [_row_cells(r) for r in rows]
    widths = [
        max(len(_HEAD[i]), *(len(c[0][i]) for c in cells)) if cells else len(_HEAD[i])
        for i in range(len(_HEAD))
    ]

    def render(parts):
        out = []
        for i, part in enumerate(parts[:-1]):
            out.append(part.rjust(widths[i]) if i in _RIGHT else part.ljust(widths[i]))
        return "  ".join(out + [parts[-1]])

    lines = [render(_HEAD)]
    for parts, failed in cells:
        line = render(parts)
        if width:
            line = clip(line, width)
        lines.append(f"{_RED}{line}{_RESET}" if failed and color else line)
    if width:
        lines[0] = clip(lines[0], width)
    return lines


def status_lines(followers, records, floors=None):
    """One text line per point history after a header: iteration, residual against floor, rate, ETA, state, diagnosis."""
    return _table(_rows(followers, records, floors))


def _follower_specs(follower, columns):
    return stage_specs(
        follower.source.stage,
        follower.names,
        (columns or {}).get(follower.source.stage),
    )


def render_panels(
    followers, records, columns=None, width=100, height=8, window=0, floors=None
):
    """Terminal text of one panel per follower and column (the per-point layout).

    ``columns`` maps a stage to the chosen column names (stage defaults otherwise).
    """
    lines = []
    for follower in sorted(followers, key=lambda f: f.source.stage != PRIMAL):
        if not follower.names:
            lines.append(f"{_title(follower.source, records)}: waiting for data")
            continue
        floor = _floor(follower.source, records, floors)
        for group, key in _follower_specs(follower, columns):
            names = _series_columns(follower, key)
            series = [(name, _tail(follower.columns[name], window)) for name in names]
            notes = []
            if _is_residual(key):
                diagnosis = _diagnosis(follower, floor)
                if diagnosis is not None and names[0] == _first_residual(follower):
                    notes.append(
                        analysis.summary_line(diagnosis, series[0][1][-1], floor)
                    )
                notes.append(
                    f"{_DIM}full history {_RESET}{_sparkline(follower.columns[names[0]], max(10, width - 30))}"
                )
            shown = len(series[0][1])
            first = follower.count - shown
            title = f"{_title(follower.source, records)} | {group} | {follower.count} iterations"
            lines += canvas.frame(
                series,
                [first, follower.count - 1],
                max(10, width - 12),
                height,
                title=title,
                annotations=notes,
            )
            lines.append("")
    return "\n".join(lines)


def _functionals(followers, records):
    """Adjoint functional names of ``followers``, from the history labels else the solve records."""
    names = set()
    for f in followers:
        if f.source.stage != ADJOINT:
            continue
        record = _last_record(records, f.source)
        label = f.source.label or (
            record.get("label") if record and record.get("kind") == ADJOINT else ""
        )
        if label:
            names.add(str(label))
    return sorted(names)


def _heading(stage, followers, records, width):
    title = stage.upper()
    if stage == ADJOINT:
        names = _functionals(
            [f for f in followers if f.source.stage == ADJOINT], records
        )
        if names:
            title += f" ({', '.join(names)})"
    text = f"── {title} "
    return f"{_BOLD}{text}{'─' * max(0, width - len(text))}{_RESET}"


_MIN_ROW = 9  # lines of the smallest panel row: title, axis and legend overhead plus three plot rows


def _allocate(counts, cols, region):
    """Panel rows per stage and the lines left for them: ``(rows, lines, hidden_rows)``.

    ``counts`` is ``{stage: panel count}``. Every stage with panels gets its
    heading line; when the panels do not all fit at ``_MIN_ROW`` lines per
    row, each stage keeps at least one row while rows last, and one line goes
    to the ``+N more`` indicator.
    """
    need = {s: -(-n // cols) for s, n in counts.items() if n}
    lines = region - len(need)
    fit = max(1, lines // _MIN_ROW)
    if sum(need.values()) <= fit:
        return need, lines, 0
    lines -= 1
    fit = max(1, lines // _MIN_ROW)
    rows = dict.fromkeys(need, 0)
    for stage in need:
        if sum(rows.values()) < fit:
            rows[stage] = 1
    for stage, needed in need.items():
        rows[stage] += min(needed - rows[stage], fit - sum(rows.values()))
    return (
        {s: r for s, r in rows.items() if r},
        lines,
        sum(need.values()) - sum(rows.values()),
    )


def _sections(shown, followers, records, ids, width, region, window):
    """Lines of the stage sections for the quantity panels ``shown``: heading, grid, and the ``+N more`` line."""
    cols = 2 if width >= _WIDE else 1
    by_stage = {s: [q for q in shown if q.stage == s] for s in (PRIMAL, ADJOINT)}
    rows, lines, _hidden_rows = _allocate(
        {s: len(q) for s, q in by_stage.items()}, cols, region
    )
    row_height = max(1, lines // max(1, sum(rows.values())))
    out, hidden = [], 0
    for stage, panels in by_stage.items():
        if stage not in rows:
            hidden += len(panels)
            continue
        take = panels[: rows[stage] * cols]
        hidden += len(panels) - len(take)
        wide = cols == 2 and len(take) > 1
        panel_width = width // 2 - 1 if wide else width
        drawn = [
            _quantity_panel(
                q, ids, panel_width, max(2, row_height - _overhead(q.key)), window
            )
            for q in take
        ]
        out.append(_heading(stage, followers, records, width))
        out += _grid(drawn, width, wide)
    if hidden:
        out.append(f"{_DIM}+{hidden} more (f to cycle){_RESET}")
    return out


def build_frame(run_dir, followers, records, view, info, size, color=True, now=None):
    """The screen of ``follow`` as a list of lines, never longer than ``size`` ``(columns, lines)``.

    Header, status board (primal rows first), panels and event line, in that
    order; the panels take the rows the rest leaves. By quantity they form a
    PRIMAL and an ADJOINT section (only the stages with data).
    """
    width, rows_avail = size
    now = now or time.time()
    chosen = sorted(_chosen(followers, view), key=lambda f: f.source.stage != PRIMAL)
    state = _run_state(run_dir)
    run_live = state == "RUNNING"
    elapsed = None
    if info.started:
        end = now if run_live else _mtime(os.path.join(run_dir, "STATUS")) or now
        elapsed = max(0.0, end - info.started) or None
    paused = f"{_BOLD}{_RED}PAUSED{_RESET}  " if view.paused else ""
    head = (
        f"{paused}{_BOLD}{info.run_id}{_RESET}  task {info.task or '-'}  {state or '-'}  elapsed {_fmt_duration(elapsed)}"
        f"  view {view.by}"
        + (f"  quantity {view.focus + 1}" if view.focus >= 0 else "")
        + (f"  point {view.point}" if view.point else "")
        + (f"  {view.stage}" if view.stage else "")
        + (
            f"  last {view.effective_window}"
            if view.effective_window
            else "  full history"
        )
    )
    out = [clip(head, width), clip(f"{_DIM}{_KEYS}{_RESET}", width)]
    budget = max(0, rows_avail - 1)
    table_rows = _rows(chosen, records, info.floors, run_live, now)
    board = _table(table_rows, width, color)
    cap = max(2, budget // 3)
    if len(board) > cap:
        board = board[: cap - 1] + [
            f"{_DIM}... {len(board) - cap + 1} more histories{_RESET}"
        ]
    out += board
    region = max(0, budget - len(out) - 1)

    window = view.effective_window
    if not chosen or not any(f.names for f in chosen):
        panel_lines = [f"no SU2 history with data under {run_dir} yet"]
    elif view.by == "point":
        count = (
            sum(len(_follower_specs(f, view.columns)) for f in chosen if f.names) or 1
        )
        height = max(2, region // count - 7)
        panel_lines = render_panels(
            chosen, records, view.columns, width, height, window, info.floors
        ).split("\n")
    else:
        shown = quantities(chosen, view)
        if 0 <= view.focus < len(shown):
            shown = [shown[view.focus]]
        ids = {
            id(f): i
            for i, f in enumerate(
                sorted(
                    followers,
                    key=lambda f: (f.source.point, f.source.stage, f.source.label),
                )
            )
        }
        if shown:
            panel_lines = _sections(shown, chosen, records, ids, width, region, window)
        else:
            panel_lines = [
                "none of the chosen columns is in the histories shown (su2live columns <run_dir>)"
            ]
    out += panel_lines[:region] + [""] * max(0, region - len(panel_lines))
    out.append(clip(_event_line(records, width), width))
    return [clip(line, width) for line in out[:rows_avail]]


def read_header(path):
    """Column names of the history CSV at ``path``; empty when it cannot be read or has no complete header."""
    try:
        with open(path, "rb") as stream:
            first = stream.readline()
    except OSError:
        return []
    return (
        split_header(first.decode(errors="replace").strip())
        if first.endswith(b"\n")
        else []
    )


def columns_report(run_dir):
    """Lines listing, per stage, every column in the run's histories with its meaning; defaults are starred."""
    by_stage = {PRIMAL: [], ADJOINT: []}
    for source in discover(run_dir):
        for name in read_header(source.path):
            if name not in by_stage[source.stage]:
                by_stage[source.stage].append(name)
    lines = []
    for stage, names in by_stage.items():
        if not names:
            continue
        defaults = default_columns(stage, names)
        lines.append(
            f"{stage.upper()}  (* = shown by default; 'residuals' draws every rms[...] column in one panel)"
        )
        width = max(len(n) for n in names)
        lines += [
            f"  {'*' if n in defaults else ' '} {n.ljust(width)}  {describe_column(n)}".rstrip()
            for n in names
        ]
        lines.append("")
    return lines[:-1] if lines else lines


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def write_png(followers, records, path, columns=None):
    """Write a matplotlib figure of the histories (one row per history, one column per panel).

    ``columns`` maps a stage to the chosen column names (stage defaults otherwise).
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    drawn = sorted(
        (f for f in followers if f.names), key=lambda f: f.source.stage != PRIMAL
    )
    if not drawn:
        raise ValueError("no history has data to draw")
    specs = {id(f): dict(_follower_specs(f, columns)) for f in drawn}
    groups = list(dict.fromkeys(g for f in drawn for g in specs[id(f)])) or [RESIDUALS]
    fig, axes = plt.subplots(
        len(drawn),
        len(groups),
        figsize=(5.5 * len(groups), 2.6 * len(drawn)),
        squeeze=False,
        dpi=150,
    )
    for row, follower in enumerate(drawn):
        for col, group in enumerate(groups):
            ax = axes[row][col]
            if group not in specs[id(follower)]:
                ax.axis("off")
                continue
            names = _series_columns(follower, specs[id(follower)][group])
            for index, name in enumerate(names):
                ax.plot(
                    follower.columns[name], label=name, color=f"C{index % 10}", lw=1.2
                )
            if names:
                ax.legend(fontsize=6)
            ax.set_xlabel("iteration" if row == len(drawn) - 1 else "")
            ax.set_ylabel(group)
            ax.set_title(_title(follower.source, records))
            ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def terminal_size():
    """``(columns, lines)`` of the terminal, 100 by 40 without one."""
    size = shutil.get_terminal_size((100, 40))
    return size.columns, size.lines
