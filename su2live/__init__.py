"""Live terminal residual plots for SU2."""

__version__ = "0.1.2"

from .analysis import Diagnosis, analyse
from .history import (
    HistoryError,
    parse_history_row,
    read_history,
    read_history_lines,
    read_history_rows,
    read_history_tail,
    split_header,
)
from .parser import History, convergence_target, history_path

__all__ = [
    "Diagnosis",
    "History",
    "HistoryError",
    "__version__",
    "analyse",
    "convergence_target",
    "history_path",
    "parse_history_row",
    "read_history",
    "read_history_lines",
    "read_history_rows",
    "read_history_tail",
    "split_header",
]
