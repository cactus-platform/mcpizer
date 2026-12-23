"""
Checks mcpizer.yaml: ``python3 -m mcpizer [file]``.

With CACTUS_API and CACTUS_TOKEN it also asks Cactus, and shows the tools that the
owner of the token would get.
"""

import os
import sys
from pathlib import Path

from . import actions, catalog
from .cactus import Cactus, Failed
from .settings import SettingsError, load


def main(args) -> int:
    path = Path(args[0]) if args else Path("mcpizer.yaml")
    try:
        settings = load(path)
    except SettingsError as e:
        print(f"{path}: {e}", file=sys.stderr)
        return 1
    print(f"{path} is valid")
    token = os.environ.get("CACTUS_TOKEN")
    if not os.environ.get("CACTUS_API") or not token:
        print("set CACTUS_API and CACTUS_TOKEN to see which tools you would get")
        return 0
    cactus = Cactus(token)
    try:
        missing = missing_operations(cactus.document())
        if missing:
            print(f"this Cactus is too old: it lacks {', '.join(missing)}", file=sys.stderr)
            return 1
        me = cactus.api("GET", "/me")
    except Failed as e:
        print(f"Cactus: {e}", file=sys.stderr)
        return 1
    tools, problems = catalog.build(cactus, settings, me)
    print(f"tools for {me.get('user') or 'nobody'}, if the limit of MCPizer's project allows them:")
    for t in tools:
        print(f"  {t.name:<32} {t.description.splitlines()[0]}")
    for p in problems:
        print(f"not offered: {p}", file=sys.stderr)
    return 1 if problems else 0


def missing_operations(document) -> list:
    has = {op.get("operationId") for path in document.get("paths", {}).values() for op in path.values()}
    return sorted(({a.operation for a in actions.ACTIONS} | {"WhoAmI"}) - has)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
