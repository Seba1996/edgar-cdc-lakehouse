"""Enable `python -m sec_ingestor` execution."""

import sys

from sec_ingestor.cli import main

if __name__ == "__main__":
    sys.exit(main())
