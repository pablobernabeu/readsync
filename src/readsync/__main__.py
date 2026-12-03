"""Run the readsync command as ``python -m readsync``."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
