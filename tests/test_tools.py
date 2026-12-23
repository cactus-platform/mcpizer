import io
import zipfile

import jsonschema
import pytest
from conftest import READ, Failed, FakeCactus, function, marked

from mcpizer import actions, catalog
from mcpizer.__main__ import missing_operations
from mcpizer.settings import SettingsError, read


def build(cactus, text):
    tools, problems = catalog.build(cactus, read("version: 1\n" + text), cactus.api("GET", "/me"))
    return {t.name: t for t in tools}, problems


def names(functions, text="discover: [text-tools]"):
    tools, problems = build(FakeCactus(functions=functions), text + "\ncactus_api: []")
    return list(tools), problems


def test_only_marked_functions_of_trusted_places():
    found, problems = names([
        function("count", attributes=marked()), function("plain"), function("off", attributes={"mcpizer": {"v1": {"tool": False}}}),
        function("elsewhere", project="other", attributes=marked()), function("closed", callable=False, attributes=marked()),
        function("odd", attributes={"mcpizer": "yes"}),
    ])
    assert (found, problems) == (["text-tools_count"], [])
    assert names([function("count", attributes=marked())], "discover: []") == ([], [])


def test_names():
    found, _ = names([function("Orders.create", project="my shop", attributes=marked()), function("b", project="my shop", attributes=marked(name="best"))],
                     "discover: [my shop]")
    assert found == ["best", "my_shop_Orders_create"]
    # equal names fall back to the default ones
    assert names([function(n, attributes=marked(name="same")) for n in "ab"])[0] == ["text-tools_a", "text-tools_b"]
    # a function cannot pass for a Cactus action
    assert names([function("a", attributes=marked(name="DeleteProject"))])[0] == ["text-tools_a"]
    for bad in ([function("a.b", attributes=marked()), function("a_b", attributes=marked())], [function("x" * 70, attributes=marked())]):
        found, problems = names(bad)
        assert found == [] and problems
    found, problems = names([function("a", attributes=marked(name="no spaces"))])
    assert found == ["text-tools_a"] and "not usable" in problems[0]


def test_what_the_assistant_reads():
    f = function("count", args=[("text", "string", True), ("fast", "bool", False), ("x", "any", False)],
                 attributes=marked(args={"text": "The words"}, read_only=True, destructive="yes"))
    t = build(FakeCactus(functions=[f]), "discover: [text-tools]")[0]["text-tools_count"]
    assert t.describe() == {
        "name": "text-tools_count", "description": "Counts.", "annotations": {"readOnlyHint": True, "destructiveHint": False},
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {
            "text": {"type": "string", "description": "The words"}, "fast": {"type": "boolean"}, "x": {}}}}
    assert names([function("f", description="", attributes=marked())])[1][0].startswith("text-tools_f: has no description")
    assert "input must be in mcpizer.yaml" in names([function("f", raw=True, attributes=marked())])[1][0]


def test_the_installer_has_the_last_word():
    functions = [function("web", raw=True, description=""), function("count", attributes=marked(name="search")), function("closed", callable=False)]
    tools, problems = build(FakeCactus(functions=functions), """
discover: [text-tools]
cactus_api: []
functions:
  search: { target: text-tools/prod/web, description: Searches., input: { q: string, n: { type: integer, required: false } } }
  gone: { target: text-tools/prod/gone }
  closed: { target: text-tools/prod/closed }
""")
    assert sorted(tools) == ["search", "text-tools_count"] and len(problems) == 2
    assert tools["search"].input["required"] == ["q"] and tools["search"].description == "Searches."


def test_calling_a_function():
    f = function("count", args=[("text", "string", True)], attributes=marked())
    cactus = FakeCactus(functions=[f])
    tool = build(cactus, "discover: [text-tools]")[0]["text-tools_count"]
    assert tool.run({"text": "a"}).value == {"ok": True}
    assert cactus.sent == [("id-text-tools", "prod", "count", {"text": "a"})]
    assert tool.run({"text": 1}).error == "text: 1 is not of type 'string'"
    assert "'text' is a required property" in tool.run({}).error and len(cactus.sent) == 1
    cactus.answers["count"] = Failed("not allowed")
    assert tool.run({"text": "a"}).error == "count: not allowed"


def test_cactus_down_hides_functions_only():
    cactus = FakeCactus()
    cactus.api = lambda method, path, **o: (_ for _ in ()).throw(Failed("failed"))
    tools, problems = catalog.build(cactus, read("version: 1\ndiscover: [a]"), {"actions": ["cactus.v1.project.list"]})
    assert [t.name for t in tools] == ["ListProjects"] and problems == ["functions of prod: failed"]


def test_actions_follow_the_installer_and_the_person():
    everything = sorted({a.needs for a in actions.ACTIONS})
    count = lambda text, may: len(build(FakeCactus(actions=may), text)[0])  # noqa: E731
    assert count("cactus_api: all", everything) == len(actions.ACTIONS) == 18
    assert count("", everything) == sum(a.reads for a in actions.ACTIONS) == 10
    assert count("", READ) == 8
    assert count("cactus_api: all", ["project.deploy"]) == 1
    assert count("cactus_api: [DeleteProject, ListProjects]", READ) == 1
    assert count("cactus_api: []", everything) == 0
    assert not any(a.reads and (a.destroys or not a.needs.endswith((".list", ".get", ".read"))) for a in actions.ACTIONS)


def act(name, arguments, answers=None):
    cactus = FakeCactus(actions=[a.needs for a in actions.ACTIONS], answers=answers)
    result = build(cactus, "cactus_api: all")[0][name].run(arguments)
    return result, cactus.sent[-1] if cactus.sent else None


@pytest.mark.parametrize("name, arguments, sent", [
    ("GetProject", {"project": "my shop"}, ("GET", "/repositories/id-shop", {}, None)),
    ("GetProject", {"project": "id-shop"}, ("GET", "/repositories/id-shop", {}, None)),
    ("UpdateProject", {"project": "my shop", "name": "x"}, ("PATCH", "/repositories/id-shop", {}, {"name": "x"})),
    ("DeleteProject", {"project": "my shop"}, ("DELETE", "/repositories/id-shop", {}, None)),
    ("GetFunction", {"project": "my shop", "function": "a/b"}, ("GET", "/functions/id-shop/prod/a%2Fb", {}, None)),
    ("GetEnvironment", {"project": "my shop", "environment": "me/shop/7"}, ("GET", "/repositories/id-shop/environments/me%2Fshop%2F7", {}, None)),
    ("RetireEnvironment", {"project": "my shop", "environment": "dev"}, ("DELETE", "/env/id-shop/dev", {}, None)),
    ("ListVariables", {"project": "my shop"}, ("GET", "/env/id-shop/prod", {}, None)),
    ("SetVariable", {"project": "my shop", "environment": "dev", "name": "A", "value": "1"}, ("PUT", "/env/id-shop/dev/A", {}, {"value": "1"})),
    ("DeleteVariable", {"project": "my shop", "name": "A"}, ("DELETE", "/env/id-shop/prod/A", {}, None)),
    ("InvokeFunction", {"project": "my shop", "function": "f", "input": {"a": 1}}, ("my shop", "prod", "f", {"a": 1})),
    ("SearchLogs", {"project": "my shop", "text": "oops", "limit": 5}, ("GET", "/logs/lines", {"project": "id-shop", "contains": "oops", "limit": 5}, None)),
])
def test_requests_of_actions(name, arguments, sent):
    result, got = act(name, arguments)
    assert (result.error, got) == ("", sent)


def test_answers_of_actions():
    assert act("ListProjects", {})[0].value == {"projects": [{"id": "id-shop", "name": "my shop", "status": "ready"}]}
    assert act("GetProject", {"project": "nope"})[0].error == "project.get on nope: no such project, or not allowed"
    refused = act("DeleteProject", {"project": "my shop"}, {("DELETE", "/repositories/id-shop"): Failed("not allowed")})[0]
    assert refused.error == "project.delete on my shop: not allowed"
    assert "Additional properties" in act("ListProjects", {"x": 1})[0].error


def test_deploy_sends_an_archive():
    answers = {("POST", "/repositories"): {"status": "pending"}}
    result, (_, _, _, body) = act("DeployProject", {"project": "my shop", "files": {"app.py": "x = 1", "src/é.py": ""}}, answers)
    assert result.value["status"] == "pending" and b"platform.cactus.repository.id" in body and b"id-shop" in body
    archive = zipfile.ZipFile(io.BytesIO(body[body.index(b"PK"):]))
    assert archive.namelist() == ["app.py", "src/é.py"] and archive.read("app.py") == b"x = 1"
    for path in ("../x", "/etc/x", "a//b", "a\\b", ".", ""):
        assert "not a path" in act("DeployProject", {"project": "my shop", "files": {path: ""}}, answers)[0].error


def test_schemas_are_valid():
    for a in actions.ACTIONS:
        jsonschema.Draft202012Validator.check_schema(a.schema())
        assert len(a.description) > 20


def test_the_schema_file_names_every_action():
    import json

    from mcpizer.settings import ROOT

    offered = json.loads((ROOT / "mcpizer.schema.json").read_text())["properties"]["cactus_api"]["anyOf"][1]["items"]["enum"]
    assert offered == [a.name for a in actions.ACTIONS]


def test_old_platforms_are_recognised():
    ids = {a.operation for a in actions.ACTIONS} | {"WhoAmI"}
    document = {"paths": {f"/{i}": {"get": {"operationId": i}} for i in ids}}
    assert missing_operations(document) == []
    del document["paths"]["/ReadLogs"]
    assert missing_operations(document) == ["ReadLogs"]


@pytest.mark.parametrize("text, message", [
    ("version: 2", "1 was expected"),
    ("{}", "'version' is a required property"),
    ("", "is not of type 'object'"),
    ("version: 1\ndiscover: ['*']", "discover.0"),
    ("version: 1\ndiscover: text-tools", "discover"),
    ("version: 1\ncactus_api: [ListUsers]", "cactus_api"),
    ("version: 1\ntools: {}", "tools"),
    ("version: 1\nfunctions: { a: { target: a/b } }", "functions.a.target"),
    ("version: 1\nfunctions: { 'a b': { target: a/b/c } }", "a b"),
    ("version: 1\ndiscover: []\ndiscover: [a]", "discover is written twice"),
    ("version: [", "not valid YAML"),
])
def test_wrong_settings(text, message):
    with pytest.raises(SettingsError, match=message.replace("*", r"\*")):
        read(text)


def test_the_example_is_valid():
    from mcpizer.settings import ROOT, load

    example = load(ROOT / "mcpizer.example.yaml")
    assert (example.discover, example.cactus_api) == ([], "read")
