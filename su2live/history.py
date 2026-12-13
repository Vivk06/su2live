"""SU2 history-file readers: one module for every way a history file is read.

Each reader keeps its own tolerance, so the name says what it accepts.

| Reader | Format | Returns | Missing or bad file |
| --- | --- | --- | --- |
| :func:`read_history` | history ``.csv`` or tecplot ``.dat``, read complete | ``{column: list[float]}``, NaN for a non-number | :class:`HistoryError` |
| :func:`read_history_rows` | history ``.csv``, read complete | ``[{column: float}]``, NaN for a non-number | ``OSError`` for a missing file; ``[]`` without a data row |
| :func:`read_history_lines` | history ``.csv`` of a finished or running solve, cached | non-blank lines | ``None`` for a missing file |
| :func:`read_history_tail` | the same | ``(iterations, residual_field, final_residual)`` | ``None`` for a missing file or fewer than two lines |
| :func:`parse_history_row` | one history CSV data line, for a reader that follows a running solve | ``{column: float}`` | NaN for a non-number; a short line gives the columns present |

The tail reader reads the last line as it stands, so a line a running solve has
half written gives the values that parse; the complete readers are for files
that are finished.
"""

import csv
import math
import os

__all__ = [
    "HistoryError",
    "parse_history_row",
    "read_history",
    "read_history_lines",
    "read_history_rows",
    "read_history_tail",
    "split_header",
]


class HistoryError(Exception):
    """A history file is missing, empty or malformed."""


_HISTORY_CACHE = {}


def _strip(token):
    return token.strip().strip('"').strip()


def split_header(line):
    """Column names of a history CSV header line, quotes and padding stripped."""
    return [_strip(name) for name in line.split(",")]


def _to_float(token):
    try:
        return float(_strip(token))
    except ValueError:
        return float("nan")


def parse_history_row(names, line):
    """``{column: float}`` of one history CSV data ``line`` under header ``names``."""
    return {name: _to_float(token) for name, token in zip(names, line.split(","))}


def _read_tecplot(path):
    names, rows = None, []
    with open(path) as stream:
        for line in stream:
            text = line.strip()
            upper = text.upper()
            if not text or upper.startswith(("TITLE", "ZONE", "#", "%")):
                continue
            if upper.startswith("VARIABLES"):
                names = [
                    _strip(t)
                    for t in text.partition("=")[2].replace(",", " ").split('"')
                    if _strip(t)
                ]
                if not names:
                    raise HistoryError(f"{path}: empty VARIABLES line")
                continue
            rows.append([_to_float(t) for t in text.replace(",", " ").split()])
    if names is None:
        raise HistoryError(f"{path}: tecplot file has no VARIABLES line")
    return names, rows


def read_history(path):
    """An SU2 history (``.csv``, or tecplot ``.dat``) as ``{column: list[float]}``.

    Column names are the file's, quotes and padding stripped (``rms[Rho]``,
    ``CD``). A value that is not a number becomes NaN. Raises
    :class:`HistoryError` for a missing, empty or row-less file.
    """
    if not os.path.isfile(path):
        raise HistoryError(f"History file not found: {path}")
    if os.path.splitext(path)[1].lower() == ".dat":
        header, rows = _read_tecplot(path)
    else:
        with open(path, newline="") as stream:
            reader = csv.reader(stream)
            try:
                header = [_strip(h) for h in next(reader)]
            except StopIteration:
                raise HistoryError(f"History file {path} is empty") from None
            rows = [[_to_float(v) for v in row] for row in reader if row]
    data = {h: [] for h in header}
    for row in rows:
        for index, h in enumerate(header):
            data[h].append(row[index] if index < len(row) else math.nan)
    if not any(data.values()):
        raise HistoryError(f"History file {path} has no data rows")
    return data


def read_history_rows(path):
    """``[{column: float}]`` of an SU2 history CSV (NaN where a value does not parse)."""
    with open(path) as stream:
        lines = [line for line in stream if line.strip()]
    if len(lines) < 2:
        return []
    names = split_header(lines[0])
    rows = []
    for line in lines[1:]:
        row = {}
        for name, value in zip(names, line.split(",")):
            try:
                row[name] = float(value)
            except ValueError:
                row[name] = math.nan
        rows.append(row)
    return rows


def read_history_lines(path):
    """Non-blank lines of an SU2 history CSV, or None when the file is absent.

    The convergence tracker and the progress console both read each finished
    solve's history; a one-entry cache keyed by path, size and modification
    time serves every read after the first.
    """
    if not path or not os.path.isfile(path):
        return None
    stat = os.stat(path)
    key = (os.path.abspath(path), stat.st_size, stat.st_mtime_ns)
    if key not in _HISTORY_CACHE:
        with open(path) as stream:
            lines = [line for line in stream if line.strip()]
        _HISTORY_CACHE.clear()
        _HISTORY_CACHE[key] = lines
    return _HISTORY_CACHE[key]


def read_history_tail(path):
    """``(iterations, residual_field, final_residual)`` from an SU2 history CSV."""
    lines = read_history_lines(path)
    if lines is None or len(lines) < 2:
        return None
    names = split_header(lines[0])
    values = [value.strip() for value in lines[-1].split(",")]
    row = dict(zip(names, values))
    field = next((name for name in names if name.startswith("rms[")), None)
    try:
        iterations = int(float(row["Inner_Iter"])) + 1
    except (KeyError, ValueError):
        iterations = len(lines) - 1
    try:
        residual = float(row[field]) if field is not None else None
    except ValueError:
        residual = None
    return iterations, field, residual
