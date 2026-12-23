"""Part 1: Cactus functions as tools."""

import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

import jsonschema

from .cactus import Cactus, Failed
from .protocol import Result, Tool
from .settings import Chosen, Settings

ATTRIBUTE = "mcpizer.v1.tool"
_TYPES = {"string": "string", "number": "number", "bool": "boolean", "object": "object", "array": "array"}
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


def tools(cactus: Cactus, settings: Settings, taken: Iterable[str]) -> Tuple[List[Tool], List[str]]:
    """The functions this person may call, as tools, and why others are missing.
    ``taken`` are names that are already used."""
    found, problems = _find(cactus, settings)
    chosen: Dict[str, Tool] = {}
    marked: List[Tuple[str, str, Tool]] = []  # preferred name, default name
    for name, how in settings.functions.items():
        t = how.target
        f = found.get((t.project, t.environment, t.function))
        if f is None or not f["callable"]:
            problems.append(f"{name}: {t.project}/{t.environment}/{t.function} does not exist, or you may not call it")
        elif name in taken:
            problems.append(f"{name}: a Cactus action has that name")
        else:
            _add(problems, name, lambda: chosen.__setitem__(name, _tool(cactus, name, f, how)))
    for (project, environment, function), f in found.items():
        if (project, environment) not in settings.discover or not _marks(f).get("tool") or not f["callable"]:
            continue
        default = re.sub(r"[^A-Za-z0-9_-]", "_", f"{project}_{function}")
        wanted = _marks(f).get("name")
        if wanted is not None and not (isinstance(wanted, str) and _NAME.fullmatch(wanted)):
            problems.append(f"{default}: the name {wanted!r} is not usable, only letters, digits, _ and - are")
            wanted = None
        _add(problems, default, lambda: marked.append((wanted or default, default, _tool(cactus, default, f))))

    used = set(taken) | set(chosen)
    times = Counter(name for name, _, _ in marked)
    names = [default if times[name] > 1 or name in used else name for name, default, _ in marked]
    times = Counter(names)
    out = list(chosen.values())
    for name, (_, _, tool) in zip(names, marked):
        if times[name] > 1 or name in used:
            problems.append(f"{name}: several tools would have that name")
        elif not _NAME.fullmatch(name):
            problems.append(f"{name}: longer than 64 characters, give it a shorter name")
        else:
            out.append(_named(tool, name))
    return sorted(out, key=lambda t: t.name), problems


def _add(problems: List[str], name: str, make) -> None:
    try:
        make()
    except ValueError as e:
        problems.append(f"{name}: {e}")


def _find(cactus: Cactus, settings: Settings) -> Tuple[Dict[Tuple[str, str, str], Dict[str, Any]], List[str]]:
    """The functions of the places that settings name, by project, environment and name."""
    by_hand = {f.target.environment for f in settings.functions.values()}
    out, problems = {}, []
    for environment in sorted(by_hand | {e for _, e in settings.discover}):
        query = {"environment": environment, "attribute": None if environment in by_hand else ATTRIBUTE}
        try:
            for f in cactus.api("GET", "/functions", query=query):
                out[f["project"]["name"], environment, f["name"]] = f
        except Failed as e:
            problems.append(f"functions of {environment}: {e}")
    return out, problems


def _marks(f: Dict[str, Any]) -> Dict[str, Any]:
    at: Any = f.get("attributes")
    for name in ("mcpizer", "v1"):
        at = at.get(name) if isinstance(at, dict) else None
    return at if isinstance(at, dict) else {}


def _tool(cactus: Cactus, name: str, f: Dict[str, Any], how: Optional[Chosen] = None) -> Tool:
    marks = _marks(f)
    description = (how and how.description) or marks.get("description") or f.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError("has no description, so an assistant could only guess what it does")
    schema = how.input if how and how.input is not None else _input(f, marks)
    project, environment, function = f["project"]["id"], f["environment"], f["name"]

    def run(arguments: Dict[str, Any]) -> Result:
        wrong = misfit(schema, arguments)
        if wrong:
            return Result(error=wrong)
        try:
            return Result(cactus.call(project, environment, function, arguments))
        except Failed as e:
            return Result(error=f"{function}: {e}")

    return Tool(name, description.strip(), schema, run, marks.get("read_only") is True, marks.get("destructive") is True)


def _named(t: Tool, name: str) -> Tool:
    return Tool(name, t.description, t.input, t.run, t.read_only, t.destructive)


def _input(f: Dict[str, Any], marks: Dict[str, Any]) -> Dict[str, Any]:
    if f.get("raw"):
        raise ValueError("reads the request itself, so its input must be in mcpizer.yaml")
    about = marks.get("args") if isinstance(marks.get("args"), dict) else {}
    properties: Dict[str, Any] = {}
    for a in f["args"]:
        p = properties[a["name"]] = {}
        if a.get("type") in _TYPES:
            p["type"] = _TYPES[a["type"]]
        if isinstance(about.get(a["name"]), str):
            p["description"] = about[a["name"]]
    out: Dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
    required = [a["name"] for a in f["args"] if a.get("required")]
    if required:
        out["required"] = required
    return out


def misfit(schema: Dict[str, Any], arguments: Dict[str, Any]) -> str:
    """What is wrong with arguments, or nothing."""
    error = jsonschema.exceptions.best_match(jsonschema.Draft202012Validator(schema).iter_errors(arguments))
    if error is None:
        return ""
    where = ".".join(map(str, error.absolute_path))
    return f"{where}: {error.message}" if where else error.message
