"""Allow running via `python3 -m citations_checker`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
