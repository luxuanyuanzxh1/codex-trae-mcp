"""One-shot local MCP client for testing either mailbox role.

Only sends the explicitly requested tool call; does not generate task results.
Arguments are JSON on stdin. Responses are actual bridge stdio responses.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def call(role, tool, arguments):
    script = Path(__file__).with_name("bridge.py")
    with subprocess.Popen([sys.executable, str(script), "--role", role], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8") as proc:
        def rpc(request):
            proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())
        init = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "codex-chat-local-transport", "version": "1.0"}}})
        if "error" in init:
            raise RuntimeError("MCP initialization failed")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()
        response = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": tool, "arguments": arguments}})
        proc.stdin.close()
        proc.wait(timeout=5)
        if proc.returncode or proc.stderr.read():
            raise RuntimeError("MCP transport failed")
        return response


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=["codex", "trae"], default="codex")
    parser.add_argument("tool")
    args = parser.parse_args()
    print(json.dumps(call(args.role, args.tool, json.load(sys.stdin)), ensure_ascii=False))
