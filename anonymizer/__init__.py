import os
from pathlib import Path

# Outside the package, so that an update does not download them again.
MODELS = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "ai-cli-anonymizer" / "models"
