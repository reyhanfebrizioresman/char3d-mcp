"""Reap one Blender child when the MCP process closes its lifetime pipe.

The pipe exists before this process is spawned. EOF survives a parent SIGKILL
at any point, including before Blender has imported the engine bootstrap.
"""
import os
import shutil
import subprocess
import sys
import threading


def main():
    startup = sys.argv[1]
    proc = subprocess.Popen(sys.argv[2:], stdin=subprocess.DEVNULL)

    def watch_owner():
        try:
            os.read(0, 1)  # The owner never writes. Its last writer closes on exit.
        finally:
            proc.kill()

    try:
        threading.Thread(target=watch_owner, daemon=True).start()
        return proc.wait()
    finally:
        proc.kill()
        proc.wait()
        # The MCP can disappear before it has consumed its ready file.
        shutil.rmtree(startup, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
