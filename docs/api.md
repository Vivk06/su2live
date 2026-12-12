# Monitoring and parser API

`su2live follow <directory>` watches SU2 histories without launching a solver.
`su2live status <directory>` prints one summary per history. `su2live columns
<directory>` lists columns. A directory may contain plain `*history*.csv`
files or the parent layout (`su2_workdir/`, `final/`, `evaluations/`). Run
metadata is optional. `status --out <path>.png` needs `su2live[png]`.

The `su2live.history` module provides `split_header`, `parse_history_row`,
`read_history`, `read_history_rows`, `read_history_lines` and
`read_history_tail`. `read_history` returns lists of floats for CSV and
Tecplot histories; invalid cells become NaN. Missing or rowless files raise
`HistoryError`. Row and tail readers retain their documented tolerance for
missing files and partial rows. `su2live.parser.History` incrementally reads
residual series, while `su2live.monitor.Follower` incrementally reads all
columns and resets on restart or repeated headers.
