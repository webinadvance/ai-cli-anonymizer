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
    old, choices = DATA / "cli-anonymizer", "known.json"
    try:
        if old.is_dir() and not STATE.exists():
            STATE.parent.mkdir(parents=True, exist_ok=True)
            old.rename(STATE)
        elif (old / choices).is_file() and not (STATE / choices).exists():
            # The choices can only be read with their own key. It goes first: an interruption leaves nothing unreadable.
            for name in ("key", choices):
                if (old / name).is_file():
                    (old / name).replace(STATE / name)
        elif (old / choices).is_file():
            print(f"[zytto] The saved choices in {old} are not used, those in {STATE} are. Delete the old folder if you do not need it.", file=sys.stderr)
    except OSError as e:  # never start a session with the user's choices silently missing
        raise SystemExit(f"[zytto] Your saved choices in {old} could not be moved to {STATE} ({type(e).__name__}). Move them yourself, or delete the old folder.") from None
    models = DATA / "ai-cli-anonymizer" / "models"
    if models.is_dir() and not MODELS.exists():
        try:
            MODELS.parent.mkdir(parents=True, exist_ok=True)
            models.rename(MODELS)
        except OSError as e:
            print(f"[zytto] {models} could not be moved to {MODELS} ({type(e).__name__}). Move it yourself to keep it.", file=sys.stderr)
