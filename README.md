# su2live

I use this fork alongside mdao-su2 to follow and diagnose SU2 history files from a terminal. The parser and
monitor work without SU2, an optimizer, or the parent repository.

## Install

Install the released source with a Python 3.11 or newer interpreter:

```bash
python -m pip install "su2live @ git+https://github.com/Vivk06/su2live.git@v0.1.2"
```

For development, run `python -m pip install -e .` in a checkout. PNG
export needs `python -m pip install -e '.[png]'`.

## Commands

```bash
su2live follow examples --once
su2live status examples
su2live columns examples
su2live status examples --out /tmp/su2live-status.png
```

`follow` redraws as histories grow. On a terminal, space pauses, `f`
changes quantity, `p` changes point, `a` changes stage, `w` toggles the
window, and `q` quits. `--once` prints one frame. The commands read files
only and never launch a solver. See [the API guide](docs/api.md) for Python
history readers and supported directory layouts.

## Development checks

Run `ruff check --no-cache .`, `ruff format --check --no-cache .` and
`python tests/test_su2live.py` and
`python -m unittest discover -s tests` from the checkout.

## License and source

MIT. See [LICENSE](LICENSE) and [PROVENANCE.md](PROVENANCE.md) for upstream
attribution and local changes.
