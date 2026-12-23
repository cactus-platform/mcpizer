"""
The whole thing on a running Cactus, through the official MCP client:

    CACTUS_API=http://... CACTUS_TOKEN=<admin token> python3 tests/end_to_end.py

It creates projects and users of its own, and deletes the projects at the end.
"""

import asyncio
import io
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parent.parent
API, ADMIN = os.environ["CACTUS_API"].rstrip("/"), os.environ["CACTUS_TOKEN"]
RUN = secrets.token_hex(3)
TOOLS, MCPIZER, CLOSED = f"text-tools-{RUN}", f"cactus-mcpizer-{RUN}", f"closed-{RUN}"

# Without a version, Docker may reuse a layer with an older cactuskit.
KIT = "cactuskit>=0.5,<1"

TEXT_TOOLS = '''
from cactuskit import ApiMethod, HttpStatus, cactuize

@cactuize(method=ApiMethod.POST, attributes={"mcpizer.v1": {"tool": True, "read_only": True, "args.text": "The text"}})
def count(text: str):
    """Count characters, words and lines."""
    print("counting")
    return {"characters": len(text), "words": len(text.split()), "lines": len(text.splitlines())}

@cactuize(method=ApiMethod.POST, visibility=["CALLER/prod/mcp"], attributes={"mcpizer.v1.tool": True})
def reverse(text: str):
    """Reverse a text."""
    if not text:
        return HttpStatus.HTTP_CUSTOM(400), {"error": "send a text"}
    return {"reversed": text[::-1]}

@cactuize(method=ApiMethod.POST, visibility="private", attributes={"mcpizer.v1.tool": True})
def secret():
    """Not for functions."""
    return {}
'''


def request(method, path, body=None, kind="application/json", token=ADMIN):
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    r = urllib.request.Request(API + path, data, {"Authorization": f"Bearer {token}", "Content-Type": kind}, method=method)
    try:
        with urllib.request.urlopen(r, timeout=120) as reply:
            raw = reply.read()
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path}: {e.code} {e.read().decode()}")
    return json.loads(raw).get("data") if raw else None


def deploy(name, files):
    files = {"requirements.txt": KIT, **files}
    # CACTUSKIT names a folder with a cactuskit that is not released yet
    if os.environ.get("CACTUSKIT"):
        kit = Path(os.environ["CACTUSKIT"])
        files = {**files, **{f"cactuskit/{p.name}": p.read_text() for p in kit.glob("*.py")}}
        files["requirements.txt"] = files["requirements.txt"].replace(KIT, "cactuskit")
    project = request("POST", "/api/v1/repositories", {"name": name})["repository"]["id"]
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for path, text in files.items():
            z.writestr(path, text)
    form = (f'--x\r\nContent-Disposition: form-data; name="platform.cactus.repository.id"\r\n\r\n{project}\r\n'
            '--x\r\nContent-Disposition: form-data; name="platform.cactus.repository.source"; filename="a.zip"\r\n\r\n').encode()
    request("POST", "/api/v1/repositories", form + archive.getvalue() + b"\r\n--x--\r\n", "multipart/form-data; boundary=x")
    for _ in range(150):
        status = request("GET", f"/api/v1/repositories/{project}")["status"]
        if status in ("ready", "failed"):
            break
        time.sleep(2)
    expect(status, "ready", f"deploy of {name}")
    return project


def person(role, on=TOOLS, *more):
    name = f"{role}-{RUN}"
    request("POST", "/api/v1/users", {"name": name})
    for r, o in [(role, on), *more]:
        request("POST", "/api/v1/roles", {"user": name, "role": r, **({"on": o} if o else {})})
    return name, request("POST", f"/api/v1/users/{name}/tokens", {"name": "test"})["token"]


def expect(got, want, what):
    if got != want:
        raise SystemExit(f"FAILED {what}:\n  got  {got!r}\n  want {want!r}")
    print(f"ok  {what}")


def connect(url, token, mode="auto"):
    http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=70)
    return Client(streamable_http_client(url, http_client=http), mode=mode)


async def call(client, tool, **arguments):
    result = await client.call_tool(tool, arguments)
    return result.content[0].text if result.is_error else result.structured_content


async def main():
    ids = {TOOLS: deploy(TOOLS, {"cactus.yaml": "version: 1\n", "app.py": TEXT_TOOLS.replace('visibility=["CALLER/prod/mcp"], ', "")})}
    try:
        await check(ids)
        print("\nEND TO END OK")
    finally:
        for project in ids.values():
            request("DELETE", f"/api/v1/repositories/{project}?force=true")


async def check(ids):
    files = {str(p.relative_to(ROOT)): p.read_text() for p in [*ROOT.glob("*.py"), *ROOT.glob("mcpizer/*.py"), ROOT / "cactus.yaml",
                                                              ROOT / "requirements.txt", ROOT / "mcpizer.schema.json"]}
    files["mcpizer.yaml"] = f"version: 1\ndiscover: [{TOOLS}]\ncactus_api: all\n"
    ids[MCPIZER] = deploy(MCPIZER, files)
    # now that MCPizer exists, reverse can name it
    ids[CLOSED] = deploy(CLOSED, {"app.py": "from cactuskit import cactuize\n\n@cactuize()\ndef f():\n    return {}\n"})
    url = f"{API}/run/{ids[MCPIZER]}/prod/mcp"
    viewer, deployer, owner = person("viewer"), person("deployer"), person("owner", TOOLS, ("creator", None))
    request("DELETE", f"/api/v1/repositories/{ids.pop(TOOLS)}")
    ids[TOOLS] = deploy(TOOLS, {"cactus.yaml": "version: 1\n", "app.py": TEXT_TOOLS.replace("CALLER", MCPIZER)})
    for name, _ in (viewer, deployer, owner):  # a new project inherits nothing from the old one
        request("POST", "/api/v1/roles", {"user": name, "role": name.split("-")[0], "on": TOOLS})

    anonymous = httpx2.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    expect(anonymous.status_code, 401, "nobody gets anything without a token")

    request("PUT", f"/api/v1/limits/{MCPIZER}", {"allow": ["cactus.role.owner@*", "cactus.v1.project.create@*"]})
    count, reverse = f"{TOOLS}_count", f"{TOOLS}_reverse"
    reading = {"ListProjects", "GetProject", "ListFunctions", "GetFunction", "ListEnvironments", "GetEnvironment", "ListVariables", "GetVariable"}
    changing = {"UpdateProject", "DeployProject", "InvokeFunction", "SetVariable", "DeleteVariable", "ReadLogs", "SearchLogs"}

    for mode, version in (("auto", "2026-07-28"), ("legacy", "2025-11-25")):
        async with connect(url, viewer[1], mode) as c:
            expect(c.protocol_version, version, f"MCP version in mode {mode}")
            tools = {t.name: t for t in (await c.list_tools()).tools}
            expect(set(tools), reading | {count}, "a viewer sees what is public, and may only read")
            expect(tools[count].input_schema["properties"]["text"], {"type": "string", "description": "The text"}, "inputs come from the code")
            expect(await call(c, count, text="one two"), {"characters": 7, "words": 2, "lines": 1}, "a viewer calls count")
            expect([p["name"] for p in (await call(c, "ListProjects"))["projects"]], [TOOLS], "a viewer lists their only project")
            expect(await call(c, "GetProject", project=CLOSED), f"project.get on {CLOSED}: no such project, or not allowed", "and finds no other")
            try:
                await c.call_tool("DeleteProject", {"project": TOOLS})
                raise SystemExit("FAILED: a viewer called DeleteProject")
            except Exception as e:
                expect("Unknown tool" in str(e), True, "a viewer has no DeleteProject")

    async with connect(url, deployer[1]) as c:
        expect({t.name for t in (await c.list_tools()).tools}, reading | changing | {count, reverse}, "a deployer sees more, private functions excepted")
        expect(await call(c, reverse, text="abc"), {"reversed": "cba"}, "a deployer calls reverse, which only accepts MCPizer")
        expect(await call(c, reverse, text=""), "reverse: send a text", "the message of a function reaches the assistant")
        expect("counting" in [l["message"] for l in (await call(c, "SearchLogs", project=TOOLS, text="count"))["lines"]], True, "a deployer searches logs")
        expect(await call(c, "InvokeFunction", project=TOOLS, function="secret", input={}), f"function.invoke on {TOOLS}/secret: no such function, or not allowed",
               "a private function refuses MCPizer whoever asks")
        await call(c, "SetVariable", project=TOOLS, name="A_KEY", value="hunter2")
        shown = [await call(c, "ListVariables", project=TOOLS), await call(c, "GetVariable", project=TOOLS, name="A_KEY")]
        expect((shown[0]["names"], "hunter2" in str(shown)), (["A_KEY"], False), "variables have names, never values")

    async with connect(url, owner[1]) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        expect(names - reading - changing - {count, reverse}, {"CreateProject", "DeleteProject", "RetireEnvironment"}, "an owner sees everything else")
        mine = f"assistant-{RUN}"
        ids[mine] = (await call(c, "CreateProject", name=mine))["id"]
        source = "from cactuskit import cactuize\n\n@cactuize()\ndef hello(name: str = 'you'):\n    return {'hello': name}\n"
        expect((await call(c, "DeployProject", project=mine, files={"app.py": source}))["status"], "pending", "an owner deploys")
        for _ in range(60):
            status = (await call(c, "GetProject", project=mine))["status"]
            if status in ("ready", "failed"):
                break
            await asyncio.sleep(2)
        expect(await call(c, "InvokeFunction", project=mine, function="hello", input={"name": "ada"}), {"hello": "ada"}, "and calls what was deployed")
        await call(c, "DeleteProject", project=mine)
        ids.pop(mine)
        expect([p["name"] for p in (await call(c, "ListProjects"))["projects"]], [TOOLS], "and deletes it")

    request("PUT", f"/api/v1/limits/{MCPIZER}", {"allow": ["cactus.role.viewer@*"]})
    async with connect(url, owner[1]) as c:
        expect({t.name for t in (await c.list_tools()).tools}, reading | {count}, "with a viewer limit, even an owner only reads")
    request("PATCH", f"/api/v1/users/{owner[0]}", {"disabled": True})
    expect(httpx2.post(url, json={}, headers={"Authorization": f"Bearer {owner[1]}"}).status_code, 401, "a disabled user is refused at once")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    asyncio.run(main())
