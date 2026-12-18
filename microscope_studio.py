"""Point d'entrée de MicroScope Studio (aussi utilisé par PyInstaller).

Lancement en développement :  python microscope_studio.py
"""

from __future__ import annotations

import sys

from app.main import main

if __name__ == "__main__":
    sys.exit(main())
