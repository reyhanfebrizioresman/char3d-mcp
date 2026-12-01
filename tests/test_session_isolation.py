"""Linux lifecycle regression using real stdio MCP processes and headless Blender.

Run after installing requirements in this checkout: .venv/bin/python tests/test_session_isolation.py
Only the test's descendants, temporary workspaces and kernel-assigned ports are used.
"""
import asyncio
from contextlib import asynccontextmanager, ExitStack
import errno
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcp_server.blender_client import BlenderClient, EngineError, _find_blender  # noqa: E402
from mcp_server.session_scratch import SessionScratch  # noqa: E402
from webui.security import Workspace  # noqa: E402


class MCP:
    def __init__(self, proc):
        self.proc = proc
        self.seq = 0

    async def rpc(self, method, params):
        self.seq += 1
        message = dict(jsonrpc="2.0", id=self.seq, method=method, params=params)
        self.proc.stdin.write(json.dumps(message).encode() + b"\n")
        await self.proc.stdin.drain()
        while True:
            raw = await asyncio.wait_for(self.proc.stdout.readline(), 60)
            assert raw, f"MCP exited during {method}"
            reply = json.loads(raw)
            if reply.get("id") == self.seq:
                assert "error" not in reply, reply
                return reply["result"]

    async def initialize(self):
        await self.rpc("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                                         clientInfo={"name": "char3d-test", "version": "1"}))
        self.proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        # run_mcp.sh execs the MCP interpreter. SIGKILL must target that process.
        assert b"mcp_server.server" in Path(f"/proc/{self.proc.pid}/cmdline").read_bytes().split(b"\0")

    async def tool(self, name, /, **arguments):
        result = await self.rpc("tools/call", dict(name=name, arguments=arguments))
        assert not result.get("isError"), result
        if "structuredContent" in result:
            return result["structuredContent"]
        text = result["content"][0]["text"]
        return json.loads(text) if text.startswith("{") else text

    async def close(self, kill=False):
        if kill:
            self.proc.kill()
        else:
            self.proc.stdin.close()
        code = await asyncio.wait_for(self.proc.wait(), 12)
        assert code == (-signal.SIGKILL if kill else 0), code


@asynccontextmanager
async def session(base, *, launcher=True, port=None, blender=None, settings=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("CHAR3D_")}
    env.update(CHAR3D_WORKSPACE=str(base), CHAR3D_ENV_FILE=os.devnull,
               CHAR3D_BLENDER=blender or _find_blender())
    env.update(settings or {})
    if port is not None:
        env["CHAR3D_PORT"] = str(port)
    cmd = [str(ROOT / "run_mcp.sh")] if launcher else [sys.executable, "-m", "mcp_server.server"]
    with tempfile.TemporaryFile() as log:
        p = await asyncio.create_subprocess_exec(*cmd, cwd=ROOT, env=env, stdin=subprocess.PIPE,
                                                 stdout=subprocess.PIPE, stderr=log, start_new_session=True,
                                                 limit=4 * 1024 * 1024)
        try:
            yield MCP(p)
        except BaseException:
            log.seek(0)
            print(log.read().decode(errors="replace")[-3000:], file=sys.stderr)
            raise
        finally:
            if p.returncode is None:
                # Includes a direct fixed-port child that failed before it could
                # report its PID. Private guards reap their child on pipe EOF.
                os.killpg(p.pid, signal.SIGKILL)
                await asyncio.wait_for(p.wait(), 12)


def children(pid):
    for listing in Path(f"/proc/{pid}/task").glob("*/children"):
        for child in listing.read_text().split():
            yield int(child)


def track_blender(stack, parent, pid, *, guarded, binary):
    parents = list(children(parent)) if guarded else [parent]
    assert any(pid in children(p) for p in parents), (pid, parent)
    assert Path(f"/proc/{pid}/exe").samefile(binary)
    fd = os.pidfd_open(pid)

    def cleanup():
        # A pidfd cannot signal a recycled PID, including on test failure.
        try:
            if not select.select([fd], [], [], 0)[0]:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
        finally:
            os.close(fd)
    stack.callback(cleanup)
    return fd


def wait_dead(fd):
    started = time.monotonic()
    assert select.select([fd], [], [], 8)[0], "owned Blender survived teardown"
    print(f"  Blender exited within {time.monotonic() - started:.3f}s of checking", flush=True)


def raw_ping(port):
    with socket.create_connection(("127.0.0.1", port), timeout=3) as conn, conn.makefile("rwb") as stream:
        stream.write(b'{"id":1,"cmd":"ping","params":{}}\n')
        stream.flush()
        return json.loads(stream.readline())["result"]


def rebound(stack, port):
    sock = stack.enter_context(socket.socket())
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    return sock


def check_status(stack, mcp, info, base, *, guarded=True):
    workspace = Path(info["workspace"])
    fd = track_blender(stack, mcp.proc.pid, info["pid"], guarded=guarded, binary=_find_blender())
    cmd = Path(f"/proc/{info['pid']}/cmdline").read_bytes().decode().split("\0")
    assert str(ROOT / "engine/bootstrap.py") in cmd
    assert cmd[cmd.index("--workspace") + 1] == str(workspace)
    assert cmd[cmd.index("--port") + 1] == ("0" if guarded else str(info["port"]))
    assert info == raw_ping(info["port"]), info
    assert Path(info["engine_dir"]) == ROOT / "engine" and Path(info["engine_root"]) == ROOT
    if guarded:
        assert workspace.parent == base / "sessions"
        assert workspace.stat().st_mode & 0o077 == 0
    else:
        assert workspace == base
    print(f"  MCP {mcp.proc.pid}, Blender {info['pid']} ({info['blender']}), port {info['port']}, {workspace}",
          flush=True)
    return fd


async def isolated(base, stack):
    async with session(base) as first, session(base) as second:
        await asyncio.gather(first.initialize(), second.initialize())
        for peer in (first, second):
            catalog = await peer.rpc("tools/list", {})
            assert any(tool["name"] == "engine_status" for tool in catalog["tools"])
            assert not list(children(peer.proc.pid)), "initialize/list launched a child"
        print("  Both MCPs initialized and listed tools without launching Blender", flush=True)
        one, two = await asyncio.gather(first.tool("engine_status"), second.tool("engine_status"))
        first_fd = check_status(stack, first, one, base)
        second_fd = check_status(stack, second, two, base)
        for key in ("port", "pid", "workspace", "instance_id"):
            assert one[key] != two[key], key
        assert not (await first.tool("scene_info"))["objects"]
        assert not (await second.tool("scene_info"))["objects"]
        await first.tool("add_primitive", name="OnlyFirst")
        await first.tool("save_project", path="proof.blend")
        assert [o["name"] for o in (await first.tool("scene_info"))["objects"]] == ["OnlyFirst"]
        assert not (await second.tool("scene_info"))["objects"]
        assert (Path(one["workspace"]) / "projects/proof.blend").stat().st_size > 0
        assert not (Path(two["workspace"]) / "projects/proof.blend").exists()

        await first.close(kill=True)
        wait_dead(first_fd)
        rebound(stack, one["port"])  # hold the released port through the restart
        async with session(base, launcher=False) as restarted:
            await restarted.initialize()
            fresh = await restarted.tool("engine_status")
            fresh_fd = check_status(stack, restarted, fresh, base)
            for key in ("port", "pid", "workspace", "instance_id"):
                assert fresh[key] != one[key], key
            assert not (await restarted.tool("scene_info"))["objects"]
            assert not (Path(fresh["workspace"]) / "projects/proof.blend").exists()
            with socket.socket() as probe:
                assert probe.connect_ex(("127.0.0.1", one["port"])) == errno.ECONNREFUSED
            await restarted.close()
            wait_dead(fresh_fd)
            rebound(stack, fresh["port"])
        assert (await second.tool("engine_status")) == two
        assert not (await second.tool("scene_info"))["objects"]
        await second.close()
        wait_dead(second_fd)
        rebound(stack, two["port"])


async def explicit(base, stack):
    # Keep this ephemeral allocation reserved even before Blender listens.
    # Linux permits its SO_REUSEADDR listener to bind alongside this idle socket.
    port = rebound(stack, 0).getsockname()[1]
    async with session(base, port=port) as owner:
        await owner.initialize()
        owned = await owner.tool("engine_status")
        fd = check_status(stack, owner, owned, base, guarded=False)
        async with session(base / "other-config", port=port) as attached:
            await attached.initialize()
            assert await attached.tool("engine_status") == owned
            await attached.tool("add_primitive", name="SharedFixture")
            await attached.tool("engine_shutdown")
            await attached.close()
        assert [o["name"] for o in (await owner.tool("scene_info"))["objects"]] == ["SharedFixture"]
        await owner.close()
        wait_dead(fd)
        rebound(stack, port)

    # Fixed-port mode historically leaves the direct child available if its
    # owner crashes. Reap just this test child by its verified pidfd afterwards.
    async with session(base, port=port) as owner:
        await owner.initialize()
        owned = await owner.tool("engine_status")
        fd = check_status(stack, owner, owned, base, guarded=False)
        await owner.close(kill=True)
        assert raw_ping(port)["instance_id"] == owned["instance_id"]
        signal.pidfd_send_signal(fd, signal.SIGKILL)
        wait_dead(fd)
        rebound(stack, port)


async def starting(base, stack):
    # Pause *real* Blender before bootstrap. Its bootstrap cannot run a watchdog.
    marker = base / "starting.pid"
    shim = base / "pause-blender"
    prelude = f"import os, time; open({str(marker)!r}, 'w').write(str(os.getpid())); time.sleep(240)"
    binary = _find_blender()
    shim.write_text(f"#!{sys.executable}\nimport os, sys\nos.execv({binary!r}, "
                    f"[{binary!r}, '-b', '--python-expr', {prelude!r}, *sys.argv[1:]])\n")
    shim.chmod(0o700)
    async with session(base, blender=str(shim)) as stalled:
        await stalled.initialize()
        request = asyncio.create_task(stalled.tool("engine_status"))
        deadline = time.monotonic() + 30
        while not marker.is_file() or not marker.stat().st_size:
            assert time.monotonic() < deadline
            await asyncio.sleep(0.05)
        pid = int(marker.read_text())
        fd = track_blender(stack, stalled.proc.pid, pid, guarded=True, binary=binary)
        await stalled.close(kill=True)
        await asyncio.gather(request, return_exceptions=True)
        wait_dead(fd)
        print(f"  SIGKILL before bootstrap reaped Blender {pid}", flush=True)

    # Exercise the production timeout and retry on a real stopped startup.
    # Shorten only the deadline; the subprocess, readiness file and pipe are real.
    marker.unlink()
    with patch.dict(os.environ, CHAR3D_WORKSPACE=str(base), CHAR3D_BLENDER=str(shim)):
        os.environ.pop("CHAR3D_PORT", None)
        client = BlenderClient()
        stack.callback(client.close)
        with patch("mcp_server.blender_client.STARTUP_TIMEOUT", 8):
            startup = asyncio.create_task(asyncio.to_thread(client.ensure))
            while not startup.done() and not (marker.exists() and marker.stat().st_size):
                await asyncio.sleep(0.05)
            assert marker.exists() and marker.stat().st_size, "Blender failed before reaching the stall"
            fd = track_blender(stack, os.getpid(), int(marker.read_text()), guarded=True, binary=binary)
            try:
                await startup
            except EngineError as exc:
                assert "did not become ready" in str(exc), exc
            else:
                raise AssertionError("stalled startup succeeded")
            wait_dead(fd)
        os.environ["CHAR3D_BLENDER"] = binary
        recovered = await asyncio.to_thread(client.call, "ping")
        assert recovered["workspace"] == client.workspace
        await asyncio.to_thread(client.stop)
        assert not list(base.glob("sessions/*/logs/.startup-*"))
        print("  Startup timeout reaped Blender and the same client recovered", flush=True)


class BlenderSessions(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        if (sys.platform != "linux" or not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal")
                or not Path("/proc/thread-self/children").is_file()):
            raise unittest.SkipTest("requires Linux pidfds and procfs to verify exact process ownership")
        try:
            os.close(os.pidfd_open(os.getpid()))
        except OSError as exc:
            raise unittest.SkipTest(f"pidfds unavailable: {exc}") from exc
        try:
            binary = _find_blender()
        except EngineError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        try:
            version = subprocess.check_output([binary, "--version"], text=True, timeout=15).splitlines()[0]
        except (OSError, subprocess.SubprocessError) as exc:
            raise unittest.SkipTest(f"Blender is unavailable: {exc}") from exc
        match = re.match(r"Blender (\d+)\.(\d+)", version)
        if not match or tuple(map(int, match.groups())) < (5, 2):
            raise unittest.SkipTest(f"requires Blender 5.2 LTS or newer, found {version}")

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.base = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="char3d-isolation-")))

    async def test_private_sessions_crash_restart_and_normal_eof(self):
        await isolated(self.base, self.stack)

    async def test_explicit_owner_and_borrower(self):
        await explicit(self.base, self.stack)

    async def test_stalled_startup_kill_timeout_and_retry(self):
        await starting(self.base, self.stack)

    async def test_persistent_project_and_export(self):
        projects = self.base / "tenant-library"
        exports = self.base / "deliveries"
        settings = {"CHAR3D_PROJECTS_DIR": str(projects), "CHAR3D_EXPORTS_DIR": str(exports),
                    "CHAR3D_SCRATCH_LOG_DAYS": "7"}
        async with session(self.base, settings=settings) as author:
            await author.initialize()
            info = await author.tool("engine_status")
            self.assertEqual(info["projects_dir"], str(projects))
            self.assertEqual(info["exports_dir"], str(exports))
            self.assertFalse((await author.tool("scene_info"))["objects"])
            await author.tool("add_primitive", name="Published")
            saved = await author.tool("save_project", path="episode/cast.blend")
            exported = await author.tool("export_asset", path="episode/cast.glb")
            self.assertEqual(saved["path"], str(projects / "episode/cast.blend"))
            self.assertEqual(exported["path"], str(exports / "episode/cast.glb"))
            await author.close()
            self.assertFalse(Path(info["workspace"]).exists())
        async with session(self.base, settings=settings) as reader:
            await reader.initialize()
            self.assertFalse((await reader.tool("scene_info"))["objects"])
            opened = await reader.tool("open_project", path="episode/cast.blend")
            self.assertIn("Published", opened["objects"])
            await reader.close()
        self.assertGreater(Path(saved["path"]).stat().st_size, 0)
        self.assertGreater(Path(exported["path"]).stat().st_size, 0)
        print(f"  Reopened {saved['path']} in a fresh scene; export retained at {exported['path']}", flush=True)

    async def test_discovery_only_removes_empty_session(self):
        async with session(self.base) as idle:
            await idle.initialize()
            await idle.rpc("tools/list", {})
            self.assertFalse(list(children(idle.proc.pid)))
            await idle.close()
        self.assertFalse(list((self.base / "sessions").iterdir()))


class WorkspacePolicy(unittest.TestCase):
    def test_retire_only_owned_logs_and_empty_directories(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, CHAR3D_SCRATCH_LOG_DAYS="7"):
            base = Path(temporary)
            owner = SessionScratch(base)
            active = SessionScratch(base)
            foreign = base / "sessions/session-foreign/logs"
            foreign.mkdir(parents=True)
            for root in (owner.root, active.root, foreign.parent):
                (root / "logs").mkdir(exist_ok=True)
                (root / "logs/blender.log").write_text("diagnostics")
            owner.log_identity = (owner.root / "logs/blender.log").stat()
            for name in ("projects/scene.blend", "exports/scene.glb", "renders/frame.png", "imports/photo.png"):
                artifact = owner.root / name
                artifact.parent.mkdir()
                artifact.write_bytes(b"keep")
            owner.retire()
            archive = base / "sessions/.retired-blender-logs"
            archived, = archive.iterdir()
            self.assertEqual(archived.read_text(), "diagnostics")
            old = time.time() - 8 * 86400
            os.utime(archived, (old, old))
            unexpected = archive / "user-saved.blend"
            unexpected.write_bytes(b"keep")
            os.utime(unexpected, (old, old))
            # A separate retiring session can collect only the archived log.
            SessionScratch(base).retire()
            self.assertFalse(archived.exists())
            self.assertTrue(unexpected.exists())
            self.assertTrue((foreign / "blender.log").exists())
            self.assertTrue((active.root / "logs/blender.log").exists())
            self.assertEqual(sum(p.is_file() for p in owner.root.rglob("*")), 4)

    def test_studio_routes_and_confines_configured_output_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            library = base / "library"
            library.mkdir()
            scene = library / "scene.blend"
            scene.touch()
            with patch.dict(os.environ, CHAR3D_PROJECTS_DIR=str(library)):
                ws = Workspace(base / "private")
                self.assertEqual(ws.resolve("scene.blend", "projects"), scene)
                self.assertEqual(ws.resolve("projects/scene.blend"), scene)
                self.assertEqual(ws.url(scene), "/api/files/projects/scene.blend")
                if os.name == "posix":
                    (library / "outside").symlink_to(base)
                    with self.assertRaises(ValueError):
                        ws.resolve("projects/outside/file")


if __name__ == "__main__":
    unittest.main(verbosity=2)
