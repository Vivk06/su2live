"""Live terminal residual plots for SU2."""

__version__ = "0.1.0"

from .parser import History, history_path, convergence_target
from .analysis import analyse, Diagnosis
from .history import (
    HistoryError,
    parse_history_row,
    read_history,
    read_history_lines,
    read_history_rows,
    read_history_tail,
    split_header,
)

__all__ = [
    "History", "history_path", "convergence_target", "analyse", "Diagnosis",
    "HistoryError", "parse_history_row", "read_history", "read_history_lines",
    "read_history_rows", "read_history_tail", "split_header", "__version__",
]
