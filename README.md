# Cactus MCPizer

Lets assistants use your [Cactus](https://github.com/cactus-platform/cactus) platform through
[MCP](https://modelcontextprotocol.io), the Model Context Protocol. It offers two kinds of tools:

- **your functions**: mark a Cactus function, and assistants can call it
- **Cactus itself**: list and deploy projects, read logs, set variables

Everyone uses their own Cactus token, and gets no more through MCPizer than Cactus lets them do without it.

## Install

MCPizer is an ordinary Cactus project. You need the `cactus` command, Python 3.10 or later for the check,
and a Cactus with personal tokens, project limits and `network: cactus`; the check tells if yours is too old.

**1. Deploy it.** With `CACTUS_API` and `CACTUS_TOKEN` set:

```sh
git clone https://github.com/cactus-platform/mcpizer && cd mcpizer
cp mcpizer.example.yaml mcpizer.yaml
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m mcpizer      # checks mcpizer.yaml
cactus deploy --name cactus-mcpizer .
cat .cactus-project              # the project id, for the address below
```

**2. Say what MCPizer may do at most.** Only an admin can. Until then it only reaches functions, not other
projects. Start with reading:

```sh
cactus limit set cactus-mcpizer 'cactus.role.viewer@*'
```

**3. Give each person a token.** An admin creates the user, once:

```sh
cactus user create ada
cactus role give --user ada viewer my-project
cactus user token --name assistant --expires-in 2160h ada
```

Someone who already has a personal token makes another with `cactus me token --name assistant`.

**4. Connect the assistant** to `<CACTUS_API>/run/<project id>/prod/mcp`, with the header
`Authorization: Bearer <token>`. In Claude Code:

```sh
claude mcp add --transport http cactus https://cactus.example.com/run/<project id>/prod/mcp \
  --header "Authorization: Bearer <token>"
```

Then ask it to list your Cactus projects.

## Offer a function

Mark it, in its code:

```python
from cactuskit import ApiMethod, cactuize

@cactuize(method=ApiMethod.POST, attributes={"mcpizer.v1.tool": True})
def count(text: str):
    """Count the characters, words and lines of a text."""
    return {"characters": len(text), "words": len(text.split()), "lines": len(text.splitlines())}
```

which needs `cactuskit>=0.5,<1` in the `requirements.txt` of its project. Or in its `cactus.yaml`, in any
language and without a new library:

```yaml
functions:
  count:
    attributes: { mcpizer.v1.tool: true }
```

Then name its project in `mcpizer.yaml` and deploy MCPizer again with `cactus deploy .`:

```yaml
discover: [text-tools]     # its prod environment; or text-tools/dev
```

The assistant gets the tool `text-tools_count`, described by the function's documentation and parameters.
More attributes, all under `mcpizer.v1`:

| Attribute | Meaning |
|---|---|
| `tool` | offer this function |
| `name` | name of the tool, `<project>_<function>` by default |
| `description` | what the assistant reads, the function's documentation by default |
| `args.<name>` | description of a parameter |
| `read_only` | it changes nothing |
| `destructive` | the assistant should ask first |

A `private` function also has to accept MCPizer: `visibility=["cactus-mcpizer/prod/mcp"]`.

## mcpizer.yaml

It is yours: git ignores it, so updates never touch it.

| Key | Default | Meaning |
|---|---|---|
| `version` | required | `1` |
| `discover` | none | where to look for marked functions: `project` or `project/environment` |
| `functions.<tool>` | none | offers any function: `target: project/environment/function`, and optionally `description` and `input` |
| `cactus_api` | `read` | actions on Cactus: `read`, `all`, or a list; `[]` for none |
| `origins` | none | web pages that may use MCPizer from a browser |

With `CACTUS_API` and `CACTUS_TOKEN` set, `python -m mcpizer` also shows the tools you would get, and why
others are missing.

## Actions on Cactus

| | Read | Change |
|---|---|---|
| Projects | `ListProjects` `GetProject` | `CreateProject` `UpdateProject` `DeleteProject` `DeployProject` |
| Functions | `ListFunctions` `GetFunction` | `InvokeFunction` |
| Environments | `ListEnvironments` `GetEnvironment` | `RetireEnvironment` |
| Variables | `ListVariables` `GetVariable` | `SetVariable` `DeleteVariable` |
| Logs | `ReadLogs` `SearchLogs` | |

An action appears when all three agree: `cactus_api`, the limit of the project, and the rights of the person.
For example `cactus limit set cactus-mcpizer 'cactus.role.owner@*' 'cactus.v1.project.create@*'` allows them
all. Reading logs needs more than `viewer`: allow `cactus.role.logReader@*`.

Variable values are never shown. There are no tools for users, groups, roles, tokens or limits, since an
assistant could widen its own access with them.

## Security

- Assistants act on what they read. The result of a function or a log line can hold instructions meant for
  them, and MCPizer cannot tell. Offer functions whose output you trust, and keep the limit low.
- Only name projects you trust in `discover`: assistants read what their functions say about themselves.
- Give tokens an end date. A revoked token stops working at once.
- MCPizer logs who used which tool, never the arguments or results.

## Limits

A tool has 55 seconds. A request can hold 1 MiB, and an answer over 256 KB is cut. MCPizer never repeats a
call. It speaks MCP `2026-07-28` and `2025-11-25`, without streaming.

## Development

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
CACTUS_API=... CACTUS_TOKEN=<admin token> .venv/bin/python tests/end_to_end.py    # on a Cactus for tests, with Python 3.11+
```

[MIT](LICENSE)
