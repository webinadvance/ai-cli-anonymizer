import os
import sys
from pathlib import Path

WINDOWS, MACOS = sys.platform == "win32", sys.platform == "darwin"
DATA = Path(os.environ.get("XDG_DATA_HOME") or (WINDOWS and os.environ.get("LOCALAPPDATA")) or Path.home() / ".local/share")
# Outside the package, so that an update does not download them again.
MODELS = DATA / "zytto" / "models"
STATE = DATA / "zytto" / "state"


def adopt_old_data() -> None:
    """Up to 0.3.0b2 this program was called ai-cli-anonymizer. Its models and saved choices stay in use."""
    for old, new in ((DATA / "ai-cli-anonymizer" / "models", MODELS), (DATA / "cli-anonymizer", STATE)):
        if old.is_dir() and not new.exists():
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                old.rename(new)
            except OSError as e:
                print(f"[zytto] {old} could not be moved to {new} ({type(e).__name__}). Move it yourself to keep it.", file=sys.stderr)
