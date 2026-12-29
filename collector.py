#!/usr/bin/env python3
"""Collects the figures of GitHub without a window. The timer of the old version runs “collector.py --once”."""

import sys

if __name__ == "__main__":
    try:
        from gpm.command import main

        sys.exit(main())
    except KeyboardInterrupt:  # Ctrl+C in a terminal, while it was being loaded
        sys.exit(130)
