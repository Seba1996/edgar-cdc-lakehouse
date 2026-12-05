"""CLI wrapper for the modular `sec_ingestor` package."""

from __future__ import annotations

import sys

from sec_ingestor.cli import main

if __name__ == "__main__":
    sys.exit(main())
