"""Own a private Blender session, or attach to an explicitly configured port."""
import atexit
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from engine.workspace import WorkspacePaths
from .session_scratch import SessionScratch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STARTUP_TIMEOUT = 120


class EngineError(RuntimeError):
    pass


def _find_blender():
    for cand in (os.environ.get("CHAR3D_BLENDER"),
                 os.path.expanduser("~/.local/opt/blender/blender"),
                 shutil.which("blender")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise EngineError("Blender not found. Set CHAR3D_BLENDER=/path/to/blender.")


class BlenderClient:
    def __init__(self):
        self.host = "127.0.0.1"
        self.isolated = "CHAR3D_PORT" not in os.environ
        self.port = int(os.environ.get("CHAR3D_PORT", "0"))
        base = Path(os.environ.get("CHAR3D_WORKSPACE", os.path.join(ROOT, "output"))).expanduser().resolve()
        self.scratch = SessionScratch(base) if self.isolated else None
        self.workspace = str(self.scratch.root if self.scratch else base)
        self.paths = WorkspacePaths(self.workspace)
        self.log_path = os.path.join(self.workspace, "logs", "blender.log")
        self.proc: subprocess.Popen[bytes] | None = None
        self._instance_id: str | None = None
        self._lock = threading.RLock()
        self._id = 0
        atexit.register(self.close)

    def _request(self, stream, cmd, params):
        self._id += 1
        stream.write((json.dumps({"id": self._id, "cmd": cmd, "params": params}) + "\n").encode())
        stream.flush()
        line = stream.readline()
        if not line:
            raise EngineError("engine closed the connection (see logs/blender.log)")
        return json.loads(line)

    def _send(self, cmd, params, timeout):
        with socket.create_connection((self.host, self.port), timeout=timeout) as sock, sock.makefile("rwb") as stream:
            if self._instance_id:
                # Verify on the SAME connection that will carry the command. A
                # crash and port reuse cannot redirect a mutation or shutdown.
                ping = self._request(stream, "ping", {})
                if ping.get("result", {}).get("instance_id") != self._instance_id:
                    raise EngineError("The endpoint no longer belongs to this Blender instance")
                if cmd == "ping":
                    return ping
            response = self._request(stream, cmd, params)
            if cmd == "ping" and response.get("ok"):
                # A pre-ADR shared engine can attest only its peer port.
                info = response["result"]
                info.setdefault("port", sock.getpeername()[1])
                for key in ("engine_dir", "engine_root", "pid", "workspace"):
                    info.setdefault(key, None)
            return response

    def _alive(self):
        try:
            return self._send("ping", {}, timeout=2).get("ok", False)
        except (OSError, EngineError):
            return False

    def _log_tail(self, n=30):
        try:
            with open(self.log_path, errors="replace") as f:
                return "".join(f.readlines()[-n:])
        except OSError:
            return "(no log)"

    def _start(self):
        log_dir = Path(self.log_path).parent
        log_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".startup-", dir=log_dir) as startup:
            ready = Path(startup) / "ready.json"
            cmd = [_find_blender(), "-b", "--factory-startup", "--python-exit-code", "1",
                   "--python", os.path.join(ROOT, "engine", "bootstrap.py"), "--",
                   "--port", str(0 if self.isolated else self.port), "--workspace", self.workspace,
                   "--ready-file", str(ready)]
            # Fixed-port owners retain the original direct-child lifecycle. An
            # attached client never acquires either kind of process handle.
            stdin = subprocess.DEVNULL
            if self.isolated:
                cmd = [sys.executable, os.path.join(ROOT, "mcp_server", "engine_guard.py"), startup, *cmd]
                stdin = subprocess.PIPE
            with open(self.log_path, "ab") as log:
                if self.scratch:
                    self.scratch.log_identity = os.fstat(log.fileno())
                self.proc = subprocess.Popen(cmd, stdin=stdin, stdout=log, stderr=subprocess.STDOUT,
                                             cwd=ROOT, start_new_session=self.isolated and os.name == "posix")
            try:
                deadline = time.monotonic() + STARTUP_TIMEOUT
                while not ready.is_file():
                    if self.proc.poll() is not None:
                        if not self.isolated and self._alive():
                            # Another fixed-port owner won the bind while our
                            # Blender was starting. Keep only the attachment.
                            self._reap()
                            return
                        raise EngineError(f"Blender exited early (code {self.proc.returncode}).\n{self._log_tail()}")
                    if time.monotonic() >= deadline:
                        raise EngineError(f"Blender did not become ready in {STARTUP_TIMEOUT}s.\n{self._log_tail()}")
                    time.sleep(0.05)
                info = json.loads(ready.read_text(encoding="utf-8"))
                self._instance_id = info["instance_id"]
                self.port = info["port"]
                self._send("ping", {}, timeout=2)
            except BaseException:
                self._reap()
                raise

    def close(self):
        self.stop()
        if self.scratch:
            self.scratch.retire()
        atexit.unregister(self.close)

    def _reap(self):
        """Close the guard pipe or kill our direct child, then collect its exit."""
        proc = self.proc
        if proc is None:
            return
        if proc.stdin:
            proc.stdin.close()
        else:
            proc.kill()
        proc.wait(timeout=10)
        self.proc = None
        self._instance_id = None
        if self.isolated:
            self.port = 0

    def ensure(self):
        with self._lock:
            if self.proc:
                if self.proc.poll() is None:
                    return
                self._reap()
            if self.isolated or self.port == 0 or not self._alive():
                self._start()

    def call(self, cmd, timeout=1800, **params):
        with self._lock:
            self.ensure()
            resp = self._send(cmd, params, timeout)
        if not resp.get("ok"):
            tb = resp.get("traceback", "")
            tail = "\n".join(tb.strip().splitlines()[-6:]) if tb else ""
            raise EngineError(f"{resp.get('error')}\n{tail}".strip())
        return resp["result"]

    def stop(self):
        """Shut down only the engine started by this client."""
        with self._lock:
            if self.proc is None:
                return
            try:
                if self.proc.poll() is None and self._instance_id:
                    self._send("shutdown", {}, timeout=2)
                    self.proc.wait(timeout=3)
            except (OSError, ValueError, EngineError, subprocess.TimeoutExpired):
                pass
            finally:
                self._reap()
