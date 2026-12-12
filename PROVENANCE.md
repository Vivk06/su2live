# Source provenance

This package starts from `Syphonicc/su2live` commit
`385ddbf23b4b46a06fbc360a6910ac672c8b328c` (2026-09-10).
The upstream repository is https://github.com/Syphonicc/su2live.
Its `LICENSE` is MIT, copyright 2026 Suvam Samanta, retained verbatim.

`su2live/analysis.py` and `su2live/canvas.py` incorporate the local changes
recorded in `mdao-su2-dev/src/mdao_su2/postprocess/su2live/README.md`:
long-history band-crossing diagnosis, stable series colours, shared x limits,
legend overflow and precision changes. `su2live/monitor.py` and
`su2live/history.py` originate from `mdao-su2-dev` commit `2b1965f`.
The monitor uses optional run metadata, and the history API returns plain
Python values. `su2live/cli.py` adapts the parent's `run/watch.py` command;
upstream's solver-launching CLI is not retained.

The parser and terminal commands have no required third-party dependency.
PNG export needs the optional `png` extra (`matplotlib`). Python 3.11 is
the minimum supported version because run metadata is read with `tomllib`.

For upstream updates, fetch the upstream remote on a fresh branch, review
its diff against the pinned commit above, merge, and repeat the standalone
installation, parser, CLI and parent integration gates before a new tag.
