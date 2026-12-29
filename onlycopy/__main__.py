"""Entry point for `python3 -m onlycopy`."""

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
