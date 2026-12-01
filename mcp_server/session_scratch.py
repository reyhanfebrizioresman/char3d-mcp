"""Retire this client's private workspace. User outputs are never swept."""
import os
from pathlib import Path
import re
import stat
import tempfile
import time

# Only these flat, initially empty directories are created by the engine/host.
_EMPTY_DIRS = ("logs", "renders", "exports", "projects", "imports", "remote")
_ARCHIVED_LOG = re.compile(r"session-[\w-]+\.([0-9]+)-([0-9]+)\.blender-log\Z")


class SessionScratch:
    def __init__(self, base):
        value = os.environ.get("CHAR3D_SCRATCH_LOG_DAYS")
        self.log_days = int(value) if value else None
        if self.log_days is not None and not 1 <= self.log_days <= 365:
            raise ValueError("CHAR3D_SCRATCH_LOG_DAYS must be 1..365 or unset")
        sessions = base / "sessions"
        sessions.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="session-", dir=sessions))
        self.identity = self.root.stat()
        self.log_identity: os.stat_result | None = None

    def retire(self):
        """Called only at final MCP exit, after its engine has been reaped."""
        try:
            if not os.path.samestat(self.root.lstat(), self.identity):
                return
            if self.log_days:
                self._archive_log(self.log_days)
            # rmdir cannot unlink files or directory symlinks. A saved project,
            # export, import, render, failed startup or unknown file stays put.
            for name in _EMPTY_DIRS:
                try:
                    (self.root / name).rmdir()
                except OSError:
                    pass
            self.root.rmdir()
        except OSError:
            pass  # A nonempty or unavailable workspace remains user-accessible.

    def _archive_log(self, days: int):
        # Retention only sweeps already retired log files, never a session tree.
        archive = self.root.parent / ".retired-blender-logs"
        archive.mkdir(mode=0o700, exist_ok=True)
        mode = archive.lstat()
        if not stat.S_ISDIR(mode.st_mode):
            return
        if os.name == "posix" and (mode.st_uid != os.getuid() or mode.st_mode & 0o077):
            return
        log = self.root / "logs/blender.log"
        if self.log_identity and not log.parent.is_symlink():
            try:
                info = log.lstat()
                if os.path.samestat(info, self.log_identity) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    target = archive / f"{self.root.name}.{info.st_dev}-{info.st_ino}.blender-log"
                    os.link(log, target, follow_symlinks=False)
                    target.touch()
                    log.unlink()
            except (FileExistsError, FileNotFoundError):
                pass
        cutoff = time.time() - days * 86400
        removed = 0
        for path in archive.iterdir():
            match = _ARCHIVED_LOG.fullmatch(path.name)
            if not match:
                continue
            try:
                info = path.lstat()
                if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_mtime <= cutoff
                        and (info.st_dev, info.st_ino) == tuple(map(int, match.groups()))):
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                pass  # Concurrent retirements may prune the same expired log.
            if removed == 32:
                break
