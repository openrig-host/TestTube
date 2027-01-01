"""Module entry point for `python -m testtube`."""

import sys

from testtube.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
