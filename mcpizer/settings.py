"""Reads and checks mcpizer.yaml against mcpizer.schema.json."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENVIRONMENT = "prod"


class SettingsError(Exception):
    """Something in mcpizer.yaml is wrong."""


@dataclass(frozen=True)
class Target:
    project: str
    environment: str
    function: str


@dataclass(frozen=True)
class Chosen:
    """A function that the installer offers by hand."""
    target: Target
    description: str = ""
    input: Optional[Dict[str, Any]] = None  # as JSON Schema


@dataclass(frozen=True)
class Settings:
    discover: List[Tuple[str, str]] = field(default_factory=list)  # (project, environment)
    functions: Dict[str, Chosen] = field(default_factory=dict)
    cactus_api: Any = "read"  # "read", "all" or a list of tool names
    origins: List[str] = field(default_factory=list)


class _Loader(yaml.SafeLoader):
    """Refuses a key written twice, which YAML would silently drop."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            name = self.construct_object(key, deep=True)
            if name in seen:
                raise SettingsError(f"line {key.start_mark.line + 1}: {name} is written twice")
            seen.add(name)
        return super().construct_mapping(node, deep)


def load(path: Optional[Path] = None) -> Settings:
    path = path or ROOT / "mcpizer.yaml"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SettingsError(f"{path.name} is missing: copy mcpizer.example.yaml and edit it") from None
    return read(text)


def read(text: str) -> Settings:
    try:
        data = yaml.load(text, Loader=_Loader)
    except yaml.YAMLError as e:
        raise SettingsError(f"not valid YAML: {e}") from None
    schema = json.loads((ROOT / "mcpizer.schema.json").read_text(encoding="utf-8"))
    problems = sorted(jsonschema.Draft202012Validator(schema).iter_errors(data), key=lambda e: list(map(str, e.absolute_path)))
    if problems:
        raise SettingsError("; ".join(f"{'.'.join(map(str, p.absolute_path)) or 'file'}: {p.message}" for p in problems))
    return Settings(
        discover=[_place(p) for p in data.get("discover") or []],
        functions={name: _chosen(f) for name, f in (data.get("functions") or {}).items()},
        cactus_api=data.get("cactus_api", "read"),
        origins=list(data.get("origins") or []),
    )


def _place(text: str) -> Tuple[str, str]:
    project, _, environment = text.partition("/")
    return project, environment or DEFAULT_ENVIRONMENT


def _chosen(f: Dict[str, Any]) -> Chosen:
    fields = f.get("input")
    return Chosen(Target(*f["target"].split("/")), f.get("description", ""), None if fields is None else input_schema(fields))


def input_schema(fields: Dict[str, Any]) -> Dict[str, Any]:
    """{text: string} or {text: {type: string, required: false}} as JSON Schema."""
    properties, required = {}, []
    for name, f in fields.items():
        f = {"type": f} if isinstance(f, str) else dict(f)
        if f.pop("required", True):
            required.append(name)
        properties[name] = f
    out: Dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        out["required"] = required
    return out
