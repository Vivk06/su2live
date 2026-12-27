# su2live

I use this fork alongside mdao-su2 to follow and diagnose SU2 history files from a terminal. The parser and
monitor work without SU2, an optimizer, or the parent repository.

## Install

Use Python 3.11 or newer on Linux or macOS in a virtual environment.
The CLI uses Unix terminal controls. This command installs the v0.1.2 release
from GitHub; the terminal monitor has no required third-party dependencies.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install "su2live @ git+https://github.com/Vivk06/su2live.git@v0.1.2"
su2live --help
```

PNG export needs Matplotlib. Install it with the `png` extra:

```sh
python -m pip install "su2live[png] @ git+https://github.com/Vivk06/su2live.git@v0.1.2"
```

For development, clone the repository and run `python -m pip install -e .`
from its checkout, or `python -m pip install -e '.[png]'` for PNG export.

## Commands

Point the installed command at a directory containing SU2 history files:

```sh
su2live follow /path/to/run_dir
su2live status /path/to/run_dir
su2live columns /path/to/run_dir
```

To try the included synthetic history, clone the repository and run these
commands from its checkout:

```sh
git clone https://github.com/Vivk06/su2live.git
cd su2live
su2live follow examples --once
su2live status examples
su2live columns examples
su2live status examples --out /tmp/su2live-status.png
```

The last command requires the `png` extra. `follow` redraws as histories grow.
On a terminal, space pauses, `f` changes quantity, `p` changes point, `a`
changes stage, `w` toggles the window, and `q` quits. `--once` prints one
frame. The commands read files only and never launch a solver. See [the API
guide](docs/api.md) for Python history readers and supported directory
layouts.

## Development checks

From the checkout, run `ruff check --no-cache .`,
`ruff format --check --no-cache .`,
`python tests/test_su2live.py` and
`python -m unittest discover -s tests`.

## License and source

MIT. See [LICENSE](LICENSE) and [PROVENANCE.md](PROVENANCE.md) for upstream
attribution and local changes.
