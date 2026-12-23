"""
Part 2: Cactus itself as tools.

The tools are written out here rather than generated from /openapi.json: what an
assistant reads about them matters, and nothing new is offered by surprise. The
check command compares them with the document of the platform.
"""

import io
import secrets
import zipfile
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Set

from .cactus import Cactus, Failed, at
from .functions import misfit
from .protocol import Result, Tool
from .settings import DEFAULT_ENVIRONMENT

_TEXT = {"type": "string", "minLength": 1}
_FIELDS: Dict[str, Dict[str, Any]] = {
    "project": {**_TEXT, "description": "Name or id of the project"},
    "name": _TEXT,
    "environment": {**_TEXT, "description": f"Environment, tag or preview; {DEFAULT_ENVIRONMENT} by default"},
    "function": {**_TEXT, "description": "Name of the function"},
    "invocation": {**_TEXT, "description": "Id of one call"},
    "text": {**_TEXT, "description": "Text the lines contain"},
    "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "How many lines, 50 by default"},
}
Args = Dict[str, Any]


@dataclass(frozen=True)
class Action:
    name: str
    needs: str        # the Cactus action, after cactus.v1.
    operation: str    # the operation of /openapi.json it uses
    description: str
    run: Callable[[Cactus, Args], Any]
    required: str = ""  # names of _FIELDS
    optional: str = ""
    extra: Any = None   # fields of this action only, all required
    reads: bool = False
    destroys: bool = False

    def schema(self) -> Dict[str, Any]:
        extra = self.extra or {}
        names = self.required.split() + self.optional.split()
        out: Dict[str, Any] = {"type": "object", "properties": {**{n: _FIELDS[n] for n in names}, **extra}, "additionalProperties": False}
        required = self.required.split() + list(extra)
        if required:
            out["required"] = required
        return out


def tools(cactus: Cactus, offered: Any, allowed: Set[str]) -> List[Tool]:
    """The actions the installer offers and this person may do on something."""
    return [_tool(cactus, a) for a in ACTIONS if _offered(a, offered) and "cactus.v1." + a.needs in allowed]


def _offered(a: Action, offered: Any) -> bool:
    return a.reads if offered == "read" else offered == "all" or a.name in offered


def _tool(cactus: Cactus, a: Action) -> Tool:
    schema = a.schema()

    def run(arguments: Args) -> Result:
        wrong = misfit(schema, arguments)
        if wrong:
            return Result(error=wrong)
        try:
            return Result(a.run(cactus, arguments))
        except Failed as e:
            on = "/".join(arguments[n] for n in ("project", "environment", "function") if n in arguments)
            return Result(error=f"{a.needs}{' on ' + on if on else ''}: {e}")

    return Tool(a.name, a.description, schema, run, a.reads, a.destroys)


def _projects(c: Cactus) -> List[Dict[str, Any]]:
    return [_short(p) for p in c.api("GET", "/repositories")]


def _short(p: Dict[str, Any]) -> Dict[str, Any]:
    return {k: p[k] for k in ("id", "name", "status", "updated_at") if k in p}


def _id(c: Cactus, a: Args) -> str:
    for p in _projects(c):
        if a["project"] in (p["id"], p["name"]):
            return p["id"]
    raise Failed("no such project, or not allowed")


def _env(a: Args) -> str:
    return a.get("environment", DEFAULT_ENVIRONMENT)


def _deploy(c: Cactus, a: Args) -> Any:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for path, text in a["files"].items():
            if path.startswith("/") or "\\" in path or any(part in ("", ".", "..") for part in path.split("/")):
                raise Failed(f"{path!r} is not a path inside the project")
            z.writestr(path, text)
    body, kind = _form({"platform.cactus.repository.id": _id(c, a)}, "platform.cactus.repository.source", archive.getvalue())
    answer = c.api("POST", "/repositories", data=body, kind=kind)
    return {"status": answer["status"], "next": "the build runs in the background: GetProject says ready or failed when it ends"}


def _form(fields: Dict[str, str], name: str, file: bytes):
    mark = secrets.token_hex(16)
    parts = [f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{mark}\r\nContent-Disposition: form-data; name="{name}"; filename="source.zip"\r\n'
                 "Content-Type: application/zip\r\n\r\n".encode() + file + f"\r\n--{mark}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={mark}"


def _logs(c: Cactus, a: Args) -> Any:
    query = {"project": _id(c, a), "contains": a.get("text"), **{k: a.get(k) for k in ("environment", "function", "invocation", "limit")}}
    lines = c.api("GET", "/logs/lines", query=query)
    return {"lines": [{k: l.get(k) for k in ("time", "environment", "function", "invocation", "message")} for l in lines]}


def _function(f: Dict[str, Any]) -> Dict[str, Any]:
    return {**{k: f[k] for k in ("environment", "name", "description", "args", "callable") if k in f}, "project": f["project"]["name"]}


def _done(c: Cactus, method: str, path: str, **options: Any) -> Any:
    return c.api(method, path, **options) or {"done": True}


ACTIONS = [
    Action("ListProjects", "project.list", "ListProjects", "List the Cactus projects you may see.",
           lambda c, a: {"projects": _projects(c)}, reads=True),
    Action("GetProject", "project.get", "GetProject", "Get a Cactus project and the status of its last build.",
           lambda c, a: _short(c.api("GET", at("/repositories", _id(c, a)))), "project", reads=True),
    Action("CreateProject", "project.create", "CreateProject", "Create an empty Cactus project. Deploy code to it with DeployProject.",
           lambda c, a: _short(c.api("POST", "/repositories", json={"name": a["name"]})["repository"]), "name"),
    Action("UpdateProject", "project.update", "UpdateProject", "Rename a Cactus project.",
           lambda c, a: _short(c.api("PATCH", at("/repositories", _id(c, a)), json={"name": a["name"]})), "project name"),
    Action("DeleteProject", "project.delete", "DeleteProject",
           "Delete a Cactus project with its functions, variables and history, for good.",
           lambda c, a: c.api("DELETE", at("/repositories", _id(c, a))), "project", destroys=True),
    Action("DeployProject", "project.deploy", "CreateProject",
           "Deploy source code to an existing Cactus project. Send every file of the project: what is left out is gone from the new release.",
           _deploy, "project", destroys=True, extra={"files": {
               "type": "object", "minProperties": 1, "additionalProperties": {"type": "string"},
               "description": "Content of each file by its path, such as app.py"}}),

    Action("ListFunctions", "function.list", "ListFunctions", "List the functions that an environment serves, of one Cactus project or of all.",
           lambda c, a: {"functions": [_function(f) for f in c.api("GET", "/functions", query={
               "project": _id(c, a) if "project" in a else None, "environment": _env(a)})]}, optional="project environment", reads=True),
    Action("GetFunction", "function.get", "GetFunction", "Get a Cactus function: its parameters, routes, limits and who may call it.",
           lambda c, a: c.api("GET", at("/functions", _id(c, a), _env(a), a["function"])), "project function", "environment", reads=True),
    Action("InvokeFunction", "function.invoke", "InvokeFunction", "Call any Cactus function you have the right to call. It may change things.",
           lambda c, a: c.call(a["project"], _env(a), a["function"], a["input"]), "project function", "environment", destroys=True,
           extra={"input": {"type": "object", "description": "The parameters of the function"}}),

    Action("ListEnvironments", "environment.list", "ListEnvironments", "List the environments, tags and previews of a Cactus project and their functions.",
           lambda c, a: {"environments": c.api("GET", at("/repositories", _id(c, a), "environments"))}, "project", reads=True),
    Action("GetEnvironment", "environment.get", "GetEnvironment", "Get one environment, tag or preview of a Cactus project.",
           lambda c, a: c.api("GET", at("/repositories", _id(c, a), "environments", a["environment"])), "project environment", reads=True),
    Action("RetireEnvironment", "environment.retire", "RetireEnvironment",
           "Stop serving an environment of a Cactus project. Its variables are kept, and deploying brings it back.",
           lambda c, a: c.api("DELETE", at("/env", _id(c, a), a["environment"])), "project environment", destroys=True),

    Action("ListVariables", "variable.list", "ListVariables", "List the names of the variables of an environment. Values are never shown.",
           lambda c, a: c.api("GET", at("/env", _id(c, a), _env(a))), "project", "environment", reads=True),
    Action("GetVariable", "variable.get", "GetVariable", "Tell whether a variable is set, and its version. Its value is never shown.",
           lambda c, a: c.api("GET", at("/env", _id(c, a), _env(a), a["name"])), "project name", "environment", reads=True),
    Action("SetVariable", "variable.set", "SetVariable",
           "Set a variable of an environment. The value passes through this conversation: for a secret, advise `cactus env set` instead.",
           lambda c, a: c.api("PUT", at("/env", _id(c, a), _env(a), a["name"]), json={"value": a["value"]}), "project name", "environment",
           extra={"value": _TEXT}, destroys=True),
    Action("DeleteVariable", "variable.delete", "DeleteVariable", "Delete a variable of an environment.",
           lambda c, a: _done(c, "DELETE", at("/env", _id(c, a), _env(a), a["name"])), "project name", "environment", destroys=True),

    Action("ReadLogs", "log.read", "ReadLogs", "Read the last lines that the functions of a Cactus project wrote.",
           _logs, "project", "environment function invocation limit", reads=True),
    Action("SearchLogs", "log.read", "ReadLogs", "Find the lines that contain a text in the recent logs of a Cactus project.",
           _logs, "project text", "environment function limit", reads=True),
]
