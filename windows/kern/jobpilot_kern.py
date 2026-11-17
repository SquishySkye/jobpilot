"""Einstieg für PyInstaller: baut jobpilot-kern.exe aus der lokalen Schnittstelle (jobpilot/api.py)."""

from jobpilot.api import main

if __name__ == "__main__":
    raise SystemExit(main())
