"""Who holds which files. One agent can never edit what the other holds."""
import os
from pathlib import Path

SENSITIVE_DIRS = {".ssh", ".git", ".aws", ".gnupg", ".codex", ".claude"}


def norm(path, cwd="/"):
    """Real absolute path: follows links, so a link can't sneak past a claim."""
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(str(path))))


def _key(path):  # macOS treats Foo.py and foo.py as the same file
    return Path(path.casefold()).parts


def inside(path, area):
    a = _key(area)
    return _key(path)[: len(a)] == a


def overlap(a, b):
    return inside(a, b) or inside(b, a)


def sensitive(path):
    parts = _key(path)
    return any(p in SENSITIVE_DIRS for p in parts) or parts[-1].startswith(".env")


class Claims:
    def __init__(self):
        self.held = {}  # agent -> {path: "file" | "folder"}

    def of(self, agent):
        return self.held.setdefault(agent, {})

    def conflict(self, agent, path):
        """The (other agent, path) that blocks this one, or None."""
        for other, areas in self.held.items():
            if other != agent:
                for area in areas:
                    if overlap(path, area):
                        return other, area
        return None

    def allowed(self, agent, path):
        """True only if James already gave this agent the folder it's in."""
        return (not self.conflict(agent, path) and not sensitive(path) and
                any(k == "folder" and inside(path, a) for a, k in self.of(agent).items()))

    def take(self, agent, path, kind="file"):
        if self.conflict(agent, path):
            return False
        if self.of(agent).get(path) != "folder":
            self.of(agent)[path] = kind
        return True

    def release(self, agent):
        n = len(self.of(agent))
        self.held[agent] = {}
        return n


def grantable(folder):
    """A folder James can hand over whole: never the home folder or above it."""
    return not inside(norm("~"), folder)
