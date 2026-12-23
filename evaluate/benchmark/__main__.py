"""CLI entrypoint for `python -m evaluate.benchmark`."""

from __future__ import annotations

from evaluate.benchmark.online import main

if __name__ == "__main__":
    raise SystemExit(main())
