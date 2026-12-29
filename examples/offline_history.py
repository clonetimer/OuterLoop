"""Run the installed OuterLoop six-generation synthetic example."""

import sys

from outerloop.offline_history import build_demo, main

__all__ = ["build_demo", "main"]

if __name__ == "__main__":
    sys.exit(main())
