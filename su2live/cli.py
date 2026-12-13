"""Watch a run's SU2 histories in the terminal, or summarise them once.

    su2live follow <run_dir> [--point P ...] [--primal|--adjoint|--all]
        [--by quantity|point] [--primal-columns C ...] [--adjoint-columns C ...]
        [--window N] [--interval 2] [--once]
    su2live status <run_dir> [--point P ...]
        [--primal-columns C ...] [--adjoint-columns C ...] [--out out.png]
    su2live columns <run_dir>

``follow`` shows a status board and, under a PRIMAL and an ADJOINT heading,
one panel per quantity (every point its own series; ``--by point`` gives one
panel per point history instead), sized to the terminal, and redraws every
``--interval`` seconds. ``--primal-columns`` and ``--adjoint-columns`` replace
the default columns of a stage (``residuals`` is every ``rms[...]`` column);
``columns`` lists what the run's histories offer. On a terminal it takes
the alternate screen and reads keys: space pause, ``f`` quantity focus, ``p``
point, ``a`` primal, adjoint or both, ``w`` last ``--window`` iterations or full
history, ``q`` quit. ``--once`` and a pipe draw one plain frame and exit.
``status`` prints one line per history: iterations, last residual against the
floor, rate, ETA and a diagnosis; ``--out`` also writes a figure. Optimizer history is read with
``optview`` (see docs/guides/running/learning_guide.md, "Watch a run").

Exit status: 0 done, 2 usage error or no history found.
"""

import argparse
import contextlib
import os
import re
import select
import sys
import termios
import time
import tty


def _parser():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("follow", "status"):
        summary = (
            "Follow live primal and adjoint histories"
            if name == "follow"
            else "Summarise each history once"
        )
        p = sub.add_parser(name, help=summary, description=summary)
        p.add_argument("run_dir", help="Run directory (cases/<case>/output/<run_id>)")
        p.add_argument(
            "--point",
            action="append",
            default=None,
            help="Point ID; repeat for several (default all)",
        )
        p.add_argument(
            "--primal-columns",
            nargs="+",
            default=None,
            metavar="COL",
            help="Primal columns to draw (default first residual, CL, CD, CMz); 'residuals' = all rms[...]",
        )
        p.add_argument(
            "--adjoint-columns",
            nargs="+",
            default=None,
            metavar="COL",
            help="Adjoint columns to draw (default first residual, Sens_AoA, LinSolRes); 'residuals' = all rms[...]",
        )
    sub.add_parser(
        "columns",
        help="List the columns of the run's histories",
        description="List the columns of the run's histories",
    ).add_argument("run_dir", help="Run directory (cases/<case>/output/<run_id>)")
    follow = sub.choices["follow"]
    which = follow.add_mutually_exclusive_group()
    which.add_argument("--primal", action="store_true", help="Primal histories only")
    which.add_argument("--adjoint", action="store_true", help="Adjoint histories only")
    which.add_argument(
        "--all", action="store_true", help="Primal and adjoint histories (default)"
    )
    follow.add_argument(
        "--by",
        choices=("quantity", "point"),
        default="quantity",
        help="Panel per quantity (default) or per point",
    )
    follow.add_argument(
        "--window",
        type=int,
        default=5000,
        help="Last N iterations drawn (default 5000; key w toggles)",
    )
    follow.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="Seconds between redraws (default 2)",
    )
    follow.add_argument("--once", action="store_true", help="Draw once and exit")
    sub.choices["status"].add_argument(
        "--out", default=None, help="Also write a figure of the histories"
    )
    run_dir = "cases/adodg1_naca0012_euler/output/run"
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    parser.epilog = (
        f"Examples:\nsu2live follow {run_dir} --once\nsu2live status {run_dir}"
    )
    for name, child in sub.choices.items():
        child.formatter_class = argparse.RawDescriptionHelpFormatter
        second = (
            " --once"
            if name == "follow"
            else " --out /tmp/status.png"
            if name == "status"
            else ""
        )
        second_dir = (
            run_dir if name != "columns" else "cases/adodg2_rae2822_rans_sa/output/run"
        )
        child.epilog = (
            f"Examples:\nsu2live {name} {run_dir}\nsu2live {name} {second_dir}{second}"
        )
    return parser


def _select(sources, args):
    stage = (
        "primal"
        if getattr(args, "primal", False)
        else "adjoint"
        if getattr(args, "adjoint", False)
        else None
    )
    chosen = [
        s
        for s in sources
        if (stage is None or s.stage == stage)
        and (not args.point or s.point in args.point)
    ]
    return chosen


def _open(args):
    """The live module, after checking the run directory exists."""
    from . import monitor as live

    if not os.path.isdir(args.run_dir):
        sys.exit(f"watch: run directory not found: {args.run_dir}")
    return live


class _Screen:
    """The alternate screen and cbreak keys of a terminal, restored on exit; a no-op without a TTY."""

    def __init__(self, enabled):
        self.enabled = enabled
        self._saved = None

    def __enter__(self):
        if self.enabled:
            self._saved = termios.tcgetattr(sys.stdin)
            tty.setcbreak(sys.stdin.fileno())
            sys.stdout.write("\033[?1049h\033[?25l\033[H")
            sys.stdout.flush()
        return self

    def __exit__(self, *exc):
        if self.enabled:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()
            if self._saved is not None:
                termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self._saved)
        return False

    def key(self, timeout):
        """One pending key, or "" after ``timeout`` seconds."""
        if not self.enabled:
            time.sleep(timeout)
            return ""
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        return os.read(sys.stdin.fileno(), 1).decode(errors="ignore") if ready else ""

    def draw(self, lines):
        """Cursor home, each line then clear-to-end-of-line, then clear below: no flicker."""
        sys.stdout.write(
            "\033[H"
            + "".join(f"{line}\033[K\n" for line in lines[:-1])
            + lines[-1]
            + "\033[K\033[J"
        )
        sys.stdout.flush()


def _columns(args):
    """``{stage: [column]}`` of the columns the user chose."""
    chosen = {"primal": args.primal_columns, "adjoint": args.adjoint_columns}
    return {stage: names for stage, names in chosen.items() if names}


def _check_columns(live, followers, columns, checked):
    """Exit with the available columns when a chosen one is in no history of its stage.

    A stage is checked once its histories have a header; before that the check waits.
    """
    for stage, requested in columns.items():
        if stage in checked:
            continue
        missing, available = live.missing_columns(followers, stage, requested)
        if available:
            checked.add(stage)
        if missing:
            sys.exit(
                f"watch: no {stage} column {', '.join(missing)}; available: {', '.join(available)}"
                " (su2live columns <run_dir>)"
            )


def _handle(key, view, live, followers):
    """Apply one key to the view; returns False to quit."""
    if key == "q":
        return False
    if key == " ":
        view.paused = not view.paused
    elif key == "f":
        view.cycle_focus(len(live.quantities(list(followers.values()), view)))
    elif key == "p":
        view.cycle_point(sorted({f.source.point for f in followers.values()}))
    elif key == "a":
        view.cycle_stage(
            sorted({f.source.stage for f in followers.values()}, reverse=True)
        )
    elif key == "w":
        view.window_on = not view.window_on
    return True


def follow(args):
    """Draw the selected histories, redrawing until quit or Ctrl-C (or once)."""
    live = _open(args)
    interactive = not args.once and sys.stdout.isatty() and sys.stdin.isatty()
    columns = _columns(args)
    checked = set()
    view = live.View(by=args.by, columns=columns, window=args.window)
    info = live.run_info(args.run_dir)
    followers = {}

    def refresh():
        # A run that starts after the viewer: look for new histories each pass.
        for source in _select(live.discover(args.run_dir), args):
            followers.setdefault(
                (source.path, source.stage, source.point), live.Follower(source)
            )
        for item in followers.values():
            item.poll()
        _check_columns(live, list(followers.values()), columns, checked)

    def frame():
        lines = live.build_frame(
            args.run_dir,
            list(followers.values()),
            live.point_records(args.run_dir),
            view,
            info,
            live.terminal_size(),
            color=interactive,
        )
        return lines

    if not interactive:
        with contextlib.suppress(KeyboardInterrupt):
            while True:
                refresh()
                text = (
                    "\n".join(frame())
                    if followers
                    else f"no SU2 history found under {args.run_dir} yet"
                )
                print(re.sub(r"\033\[[0-9;?]*[A-Za-z]", "", text), flush=True)
                if args.once:
                    for stage in sorted(set(columns) - checked):
                        print(
                            f"watch: no {stage} history with data yet; its columns are not checked",
                            file=sys.stderr,
                        )
                    return 0 if followers else 2
                time.sleep(args.interval)
        return 0
    with contextlib.suppress(KeyboardInterrupt), _Screen(interactive) as screen:
        next_poll = 0.0
        while True:
            now = time.monotonic()
            if not view.paused and now >= next_poll:
                refresh()
                next_poll = now + args.interval
                screen.draw(frame())
            key = screen.key(min(0.2, args.interval))
            if key:
                if not _handle(key, view, live, followers):
                    break
                screen.draw(frame())
    return 0


def status(args):
    """Print one line per history; ``--out`` writes the figure."""
    live = _open(args)
    followers = [live.Follower(s) for s in _select(live.discover(args.run_dir), args)]
    if not followers:
        print(f"watch: no SU2 history found under {args.run_dir}", file=sys.stderr)
        return 2
    for item in followers:
        item.poll()
    columns = _columns(args)
    _check_columns(live, followers, columns, set())
    records = live.point_records(args.run_dir)
    print(
        "\n".join(
            live.status_lines(followers, records, live.run_info(args.run_dir).floors)
        )
    )
    if args.out:
        live.write_png(followers, records, args.out, columns)
        print(f"wrote {args.out}")
    return 0


def list_columns(args):
    """Print the columns of each stage's histories with their meaning."""
    live = _open(args)
    lines = live.columns_report(args.run_dir)
    if not lines:
        print(f"watch: no SU2 history found under {args.run_dir}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


def main(argv=None):
    args = _parser().parse_args(argv)
    return {"follow": follow, "status": status, "columns": list_columns}[args.command](
        args
    )


if __name__ == "__main__":
    sys.exit(main())
