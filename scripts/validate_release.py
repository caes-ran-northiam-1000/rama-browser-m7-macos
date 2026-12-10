#!/usr/bin/env python3
"""Validate the pinned release target before building Rama."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rama.release_validation import main


if __name__ == "__main__":
    raise SystemExit(main())
