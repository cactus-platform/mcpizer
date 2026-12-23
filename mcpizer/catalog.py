"""The tools of one person."""

from typing import Any, Dict, List, Tuple

from . import actions, functions
from .cactus import Cactus
from .protocol import Tool
from .settings import Settings


def build(cactus: Cactus, settings: Settings, me: Dict[str, Any]) -> Tuple[List[Tool], List[str]]:
    """The tools, and the reasons why some are missing. It is built for each
    request: Cactus decides again on every call, and nobody gets the list of
    somebody else."""
    platform = actions.tools(cactus, settings.cactus_api, set(me["actions"]))
    mine, problems = functions.tools(cactus, settings, [a.name for a in actions.ACTIONS])
    return platform + mine, problems
