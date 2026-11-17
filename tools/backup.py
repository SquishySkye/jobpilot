"""Sichert Dateien vor Entwicklungsänderungen außerhalb des Quellbaums."""

from datetime import datetime
from pathlib import Path
import shutil
import sys

root = Path(__file__).resolve().parents[1]
destination = Path.home() / "Coding/Backups/jobpilot" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
for argument in sys.argv[1:]:
    source = root / argument
    if source.is_file():
        target = destination / source.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
print(destination)
