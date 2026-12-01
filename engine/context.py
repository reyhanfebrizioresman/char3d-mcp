"""Shared engine state: workspace folder and path helpers."""
import os
from .workspace import WorkspacePaths

WORKSPACE = None
LISTEN_PORT = None
PATHS = None


def init(workspace):
    global WORKSPACE, PATHS
    WORKSPACE = workspace
    PATHS = WorkspacePaths(workspace)
    for sub in ("renders", "exports", "projects", "imports"):
        os.makedirs(PATHS.resolve("", sub), exist_ok=True)


def resolve(path, default_dir=""):
    return os.fspath(PATHS.resolve(path, default_dir))
