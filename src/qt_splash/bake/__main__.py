"""``python -m qt_splash.bake`` – Overlay für den Build rechnen (siehe overlay.py)."""

import sys

from .overlay import main

sys.exit(main())
