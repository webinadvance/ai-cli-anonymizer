import os
import sys
from pathlib import Path

WINDOWS, MACOS = sys.platform == "win32", sys.platform == "darwin"
DATA = Path(os.environ.get("XDG_DATA_HOME") or (WINDOWS and os.environ.get("LOCALAPPDATA")) or Path.home() / ".local/share")
# Outside the package, so that an update does not download them again.
MODELS = DATA / "ai-cli-anonymizer" / "models"
