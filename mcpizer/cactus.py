"""The only module that talks to Cactus."""

import socket
import urllib.error
from typing import Any, Dict, Mapping, Optional
from urllib.parse import quote

from cactuskit import cactus
from cactuskit.platform import CactusError

# The time limit of the function in cactus.yaml, minus the time to answer.
TIMEOUT = 55


class Failed(Exception):
    """A request that did not work, with a message for the assistant."""


class Cactus:
    """Sends requests for the person of the current call. ``token`` replaces them
    outside of Cactus, for the check command."""

    def __init__(self, token: Optional[str] = None):
        self._headers = {"X-Cactus-Token": token} if token else {}

    def api(self, method: str, path: str, *, query: Optional[Mapping[str, Any]] = None, json: Any = None,
            data: Optional[bytes] = None, kind: str = "") -> Any:
        """Uses the Cactus API and returns the data of its answer."""
        headers = {**self._headers, **({"Content-Type": kind} if kind else {})}
        given = {k: str(v) for k, v in (query or {}).items() if v is not None}
        answer = self._send(method, "/api/v1" + path, query=given, json=json, data=data, headers=headers)
        return answer.get("data") if isinstance(answer, dict) else answer

    def call(self, project: str, environment: str, function: str, arguments: Dict[str, Any]) -> Any:
        """Calls a function."""
        return self._send("POST", at("/call", project, environment, function), json=arguments, headers=self._headers)

    def document(self) -> Dict[str, Any]:
        """The OpenAPI document of the platform."""
        return self._send("GET", "/openapi.json", headers=self._headers)

    def _send(self, method: str, path: str, **options: Any) -> Any:
        try:
            return cactus.request(method, path, timeout=TIMEOUT, **options)
        except CactusError as e:
            raise Failed(explain(e)) from None
        except (TimeoutError, socket.timeout):
            raise Failed("took too long; it may still have run") from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise Failed("took too long; it may still have run") from None
            print(f"cannot reach Cactus: {e.reason}")
            raise Failed("Cactus cannot be reached") from None
        except ValueError:
            raise Failed("the answer is not JSON") from None


def at(*parts: str) -> str:
    """A path from its parts. Names can hold any character, slashes too."""
    return parts[0] + "".join("/" + quote(p, safe="") for p in parts[1:])


def explain(e: CactusError) -> str:
    if e.status in (401, 403):
        return "not allowed"
    if e.code == "route_not_found":
        return "no such function, or not allowed"
    if e.status == 429:
        return "busy, try again"
    if e.status == 504:
        return "took too long; it may still have run"
    if e.status >= 500:
        return "failed" + (f" (invocation {e.invocation})" if e.invocation else "")
    return e.message
