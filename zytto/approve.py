"""Optional local typing support for Hyprland windows."""
from __future__ import annotations

import json
import subprocess

SERVER = "computer-use-linux"
WINDOW_KEYS = {"window_id", "pid", "terminal_pid", "element_index"}
FIELDS = {f"mcp__{SERVER}__type_text": "text", f"mcp__{SERVER}__set_value": "value"}


def _hypr(env, *args):
    try:
        r = subprocess.run(["hyprctl", *args], env=env, capture_output=True, text=True, timeout=5)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _window(env, window_id) -> dict | None:
    """The open window with exactly this id: only then is it certain where the text lands."""
    try:
        clients = json.loads(_hypr(env, "clients", "-j") or "[]")
        return next((w for w in clients if type(window_id) is int and int(w["address"], 16) == window_id), None)
    except (ValueError, KeyError, TypeError):
        return None


def approver(env: dict[str, str]):
    """For Engine.approve. Without one exact open window the placeholder itself is typed."""
    return lambda call: _window(env, call.get("window_id")) is not None
