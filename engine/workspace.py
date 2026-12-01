"""File layout used by Blender, the MCP host and the local studio."""
import os
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[1]


class WorkspacePaths:
    def __init__(self, workspace):
        self.root = Path(workspace).resolve()
        self.outputs = {}
        for folder, variable in (("projects", "CHAR3D_PROJECTS_DIR"), ("exports", "CHAR3D_EXPORTS_DIR")):
            configured = os.environ.get(variable)
            if configured:
                self.outputs[folder] = (CHECKOUT / Path(configured).expanduser()).resolve()

    def resolve(self, path, base=""):
        raw = Path(path).expanduser()
        if raw.is_absolute():
            return raw
        parts = (Path(base) / raw).parts
        if parts and parts[0] in self.outputs:
            return self.outputs[parts[0]].joinpath(*parts[1:])
        return self.root.joinpath(*parts)

    def relative(self, path):
        """Map a physical path to its workspace-relative URL/gallery name."""
        for folder, root in self.outputs.items():
            if path.is_relative_to(root):
                return Path(folder) / path.relative_to(root)
        return path.relative_to(self.root)
