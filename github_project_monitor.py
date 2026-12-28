#!/usr/bin/env python3
"""Opens the window of GitHub Project Monitor."""

import os
import sys
from pathlib import Path

from gpm import environment


def main():
    environment.prepare()
    try:
        from gpm.window import Application
    except (ImportError, ValueError) as error:
        installer = Path(__file__).resolve().parent / "install.sh"
        print(
            f"GitHub Project Monitor needs GTK 3 for Python 3: {error}\nThis installs what is missing: {installer}",
            file=sys.stderr,
        )
        return 1
    application = Application()
    sys.excepthook = application.failed
    status = application.run(sys.argv)
    if application.restart:
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])
    return status


if __name__ == "__main__":
    sys.exit(main())
