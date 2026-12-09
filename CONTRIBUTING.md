# Contributing to Raster Studio

Thanks for helping! Raster Studio values **visual fidelity, honesty about what works, and simple code**.

## Ground rules

1. **Never modify originals.** Source images stay byte-exact; edits are non-destructive and undoable.
2. **No silent loss.** If an operation can lose detail (bit depth, color, resolution, path complexity), it must warn or ask.
3. **Every mutation is a `Command`.** Don't change layer attributes directly from UI code.
4. **`raster_studio.core` must not import Qt.** The CLI, MCP server and tests depend on it headlessly.
5. **Tests with every change.** A feature is done when it works, validates input, handles errors, is tested and documented. Don't claim a test passes unless you ran it.
6. Prefer proven, small solutions. Discuss new heavyweight dependencies in an issue first; optional features go behind extras.

## Setup

```bash
git clone https://github.com/Ridwan1711/raster-studio
cd raster-studio
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -m "not slow"     # fast loop
pytest                   # full suite before opening a PR
```

## Pull requests

- Branch from `main`, keep PRs focused, and describe *what* and *why*.
- Include tests (use generated fixtures in `tests/conftest.py`; don't commit copyrighted images).
- Update `CHANGELOG.md` under *Unreleased* and any affected docs.
- Code style: type hints, small functions, docstrings on public APIs; PEP 8 line length up to 120.

## Reporting bugs

Open an issue with: OS, Python version, `raster-studio` version, steps to reproduce, and — if possible — a small image that triggers it. Logs live in `%LOCALAPPDATA%\RasterStudio\logs` (Windows), `~/Library/Logs/RasterStudio` (macOS) or `~/.local/state/raster-studio/logs` (Linux).

By contributing you agree that your contributions are licensed under the Apache License 2.0 and that you follow our [Code of Conduct](CODE_OF_CONDUCT.md).
