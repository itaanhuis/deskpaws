"""PyInstaller entry point for the bundled backend (see scripts/bundle-backend.mjs).

In development the backend runs as ``python -m companion``; packaged builds ship
this script frozen as ``deskpaws-backend`` (or ``deskpaws-backend.exe``).
"""

import multiprocessing

from companion.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # needed by frozen apps on Windows
    main()
