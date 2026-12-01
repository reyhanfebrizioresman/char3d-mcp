#!/usr/bin/env bash
# Launcher used by Claude / Codex MCP configs. Works from any current directory.
# Creates/repairs the virtualenv on first run (all setup output goes to stderr,
# because stdout is the MCP protocol channel).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
# Optional secrets (e.g. FAL_KEY) kept OUTSIDE the repo; one file serves Claude and Codex.
ENV_FILE="${CHAR3D_ENV_FILE:-$HOME/.config/char3d/env}"
if [ -f "$ENV_FILE" ]; then
  set -a; . "$ENV_FILE"; set +a
fi
# Serialize first-run installation across launchers in this checkout. A directory
# lock releases on process exit and needs no stale lockfile recovery.
python3 - >&2 <<'PY'
import fcntl
import os
from pathlib import Path
import subprocess
import sys

Path(".venv").mkdir(exist_ok=True)
lock = os.open(".venv", os.O_RDONLY)
fcntl.flock(lock, fcntl.LOCK_EX)
python = Path(".venv/bin/python")
if not python.exists() or subprocess.call([python, "-c", "import mcp"], stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL):
    print("char3d: setting up .venv ...", flush=True)
    subprocess.run([sys.executable, "-m", "venv", ".venv"], check=True)
    subprocess.run([python, "-m", "pip", "install", "-q", "-r", "requirements.txt"], check=True)
PY
exec .venv/bin/python -m mcp_server.server "$@"
