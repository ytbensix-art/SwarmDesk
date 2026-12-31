"""OpenCode MCP stdio adapter. Only the owning turn can reach its short-lived socket."""

import json
import os
import socket
import sys

sys.stdout.reconfigure(encoding="utf8")
sys.stdin.reconfigure(encoding="utf8")
tools = []


def tool(name, description, required, /, **fields):
    tools.append(
        dict(
            name=name,
            description=description,
            inputSchema=dict(
                type="object",
                additionalProperties=False,
                properties={key: {"type": typ} for key, typ in fields.items()},
                required=required,
            ),
        )
    )


tool(
    "team",
    "List teammates, read inbox, send direct message, ask help, report to lead, transfer a task, or delegate to NEW child. action: list/inbox/send/help/report/transfer/delegate. Use target id, text, optional role.",
    ["action"],
    action="string",
    target="string",
    text="string",
    role="string",
)
tool(
    "computer",
    "Use accessibility data for desktop windows/tree/focus/invoke, launch, keys, type, move, click, scroll, screenshot for user. args object keys: title, name, path, keys, text, x,y,amount.",
    ["action"],
    action="string",
    args="object",
)
tool(
    "library",
    "List, register or run reusable local Python tools. action=list/create/run. create requires name and code, run requires name and string arguments.",
    ["action"],
    action="string",
    name="string",
    code="string",
    arguments="string",
)
tool(
    "remember",
    "Save an important project preference, architecture choice, decision or outcome in user memory.",
    ["text"],
    text="string",
    kind="string",
)
if os.environ.get("DESK_ACCESS") == "auto":
    tool(
        "inspect",
        "Prefer this for pwd or ls in the project. Allowed: pwd, ls, dir, ls src, ls docs, ls tests, ls web. Other commands require the shell tool and user approval.",
        ["command"],
        command="string",
    )

for line in sys.stdin:
    try:
        data = json.loads(line)
        if "id" not in data:
            continue
        method = data.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": data["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "SwarmDesk", "version": "1.0"},
            }
        elif method == "tools/list":
            result = {"tools": tools}
        elif method == "tools/call":
            data["params"]["token"] = os.environ["DESK_BRIDGE"]
            with socket.create_connection(("127.0.0.1", int(os.environ["DESK_PORT"]))) as sock:
                sock.sendall((json.dumps(data["params"]) + "\n").encode())
                reply = json.loads(sock.makefile("rb").readline())
            result = {
                "content": [{"type": "text", "text": json.dumps(reply, ensure_ascii=False)}],
                "isError": "error" in reply,
            }
        elif method == "ping":
            result = {}
        else:
            print(
                json.dumps(
                    dict(
                        jsonrpc="2.0",
                        id=data["id"],
                        error=dict(code=-32601, message="Unsupported method"),
                    )
                ),
                flush=True,
            )
            continue
        print(json.dumps(dict(jsonrpc="2.0", id=data["id"], result=result)), flush=True)
    except Exception as e:
        print(
            json.dumps(dict(jsonrpc="2.0", id=data.get("id"), error=dict(code=-32603, message=str(e)))),
            flush=True,
        )
