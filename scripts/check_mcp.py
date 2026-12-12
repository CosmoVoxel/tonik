"""Exercise the packaged MCP server over real stdio without playing audio."""

import json
import os
import subprocess
import sys
from uuid import uuid4


def check(executable):
    proc = subprocess.Popen(
        [executable],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=dict(os.environ, TONIK_IPC_NAME="test-" + uuid4().hex),
    )
    try:

        def send(method, params, number=None):
            data = {"jsonrpc": "2.0", "method": method, "params": params}
            if number is not None:
                data["id"] = number
            print(json.dumps(data), file=proc.stdin, flush=True)
            if number is not None:
                result = json.loads(proc.stdout.readline())
                assert result["id"] == number
                return result["result"]

        hello = send(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "smoke", "version": "1"},
            },
            1,
        )
        assert hello["serverInfo"]["name"] == "tonik"
        send("notifications/initialized", {})
        tools = send("tools/list", {}, 2)["tools"]
        assert {tool["name"] for tool in tools} == {"speak", "play", "status"}
        result = send("tools/call", {"name": "status", "arguments": {}}, 3)
        assert json.loads(result["content"][0]["text"])["state"] == "off"
        proc.stdin.close()
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()


if __name__ == "__main__":
    check(sys.argv[1])
