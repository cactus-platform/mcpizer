import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcpizer import server  # noqa: E402
from mcpizer.cactus import Failed  # noqa: E402
from mcpizer.settings import read  # noqa: E402

READ = ["project.list", "project.get", "function.list", "function.get", "environment.list", "environment.get", "variable.list", "variable.get"]


def function(name, project="text-tools", callable=True, description="Counts.", args=(), **more):
    return {"project": {"id": f"id-{project}", "name": project}, "environment": "prod", "name": name, "description": description,
            "args": [dict(zip(("name", "type", "required"), a)) for a in args], "callable": callable, **more}


def marked(**keys):
    return {"mcpizer": {"v1": {"tool": True, **keys}}}


class FakeCactus:
    """A Cactus that answers from memory and remembers what was asked."""

    def __init__(self, user="ada", actions=READ, functions=(), answers=None):
        self.user, self.functions, self.answers, self.sent = user, list(functions), answers or {}, []
        self.actions = ["cactus.v1." + a for a in actions]

    def api(self, method, path, *, query=None, json=None, data=None, kind=""):
        if path == "/me":
            return {"user": self.user, "actions": self.actions, "rights": []}
        if path == "/functions":
            return [f for f in self.functions if f["environment"] == query["environment"]]
        self.sent.append((method, path, {k: v for k, v in (query or {}).items() if v is not None}, json if data is None else data))
        if path == "/repositories" and method == "GET":
            return [{"id": "id-shop", "name": "my shop", "status": "ready", "artifacts": [{"path": "private"}]}]
        answer = self.answers.get((method, path), {})
        if isinstance(answer, Exception):
            raise answer
        return answer

    def call(self, project, environment, function, arguments):
        self.sent.append((project, environment, function, arguments))
        answer = self.answers.get(function, {"ok": True})
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def settings(monkeypatch):
    def use(text):
        monkeypatch.setattr(server, "_settings", read("version: 1\n" + text))
        return server._settings

    use("")
    return use


__all__ = ["Failed", "FakeCactus", "function", "marked"]
