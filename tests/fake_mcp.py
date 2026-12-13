"""An in-process stand-in for Unreal's MCP server, serving the invented test catalog.

It speaks the same Streamable HTTP subset the real server does (JSON replies, an event
stream for ``tools/call``, a session header) and implements the four discovery tools.

``ScriptedServer`` is the opposite: a bare socket server that answers every request with
fixed bytes, for servers that misbehave (redirects, wrong ids, HTML, streams that never
end, a proxy that must never be contacted).
"""

from __future__ import annotations

import json
import socket
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from tests import fixtures

BUSY = "Not run: the Unreal Editor is running a slow task, which blocks editor tools."


class FakeUnreal:
    def __init__(self, busy_calls: int = 0) -> None:
        self.toolsets = {entry["name"]: entry for entry in fixtures.toolsets()}
        self.busy_calls = busy_calls
        self.calls: list[tuple[str, Any]] = []
        handler = self._handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/mcp"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def listing(self) -> str:
        lines = []
        for name, entry in self.toolsets.items():
            description = entry["description"]
            if name == "demo.StageTools":
                description += "\n- Works on the open stage only.\n- Coordinates are in stage units."
            lines.append(f"- {name}: {description}")
        return "\n".join(lines)

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, arguments))
        if self.busy_calls > 0:
            self.busy_calls -= 1
            return {"content": [{"type": "text", "text": BUSY}], "isError": True}
        if name == "list_toolsets":
            return {"content": [{"type": "text", "text": self.listing()}]}
        if name == "describe_toolsets":
            found, errors = {}, {}
            for toolset_name in arguments.get("toolset_names") or []:
                entry = self.toolsets.get(toolset_name)
                if entry is None:
                    errors[toolset_name] = "not found"
                    continue
                tools = entry["tools"] if arguments.get("include_schemas") else [
                    {"description": tool["description"], "name": tool["name"], "annotations": tool["annotations"]} for tool in entry["tools"]
                ]
                found[toolset_name] = {**entry, "tools": tools}
            return {"content": [{"type": "text", "text": json.dumps({"toolsets": found, "errors": errors})}]}
        if name == "describe_tools":
            tools = {tool["name"]: tool for entry in self.toolsets.values() for tool in entry["tools"]}
            wanted = arguments.get("tool_names") or []
            return {"content": [{"type": "text", "text": json.dumps({"tools": {n: tools[n] for n in wanted if n in tools}, "errors": {n: "unknown" for n in wanted if n not in tools}})}]}
        if name == "call_tool":
            if arguments.get("toolset_name") == "ToolsetRegistry.AgentSkillToolset" and arguments.get("tool_name") == "ListSkills":
                payload = {"returnValue": fixtures.SKILLS}
                return {"content": [{"type": "text", "text": json.dumps(payload)}], "structuredContent": payload}
            if arguments.get("toolset_name") in self.toolsets:
                payload = {"returnValue": {"echo": arguments}}
                return {"content": [{"type": "text", "text": json.dumps(payload)}], "structuredContent": payload}
            return {"content": [{"type": "text", "text": "Unknown tool"}], "isError": True}
        return {"content": [{"type": "text", "text": f"no tool {name}"}], "isError": True}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def do_DELETE(self) -> None:  # noqa: N802
                self.send_response(200)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                message = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                method = message.get("method")
                if method != "initialize" and self.headers.get("Mcp-Session-Id") != "session-1":
                    self.send_response(400)
                    self.end_headers()
                    return
                if "id" not in message:
                    self.send_response(202)
                    self.end_headers()
                    return
                if method == "initialize":
                    result: dict[str, Any] = {"protocolVersion": "2025-11-25", "serverInfo": {"name": "unreal-mcp", "version": "fake"}, "capabilities": {"tools": {}}, "instructions": "be kind"}
                elif method == "tools/list":
                    result = {"tools": [{"name": name, "inputSchema": {"type": "object"}} for name in ("list_toolsets", "describe_toolsets", "describe_tools", "call_tool")]}
                elif method == "tools/call":
                    result = owner.call(message["params"]["name"], message["params"].get("arguments") or {})
                else:
                    result = {}
                body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()
                stream = method == "tools/call"
                data = b'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\ndata: ' + body + b"\n\n" if stream else body
                self.send_response(200)
                self.send_header("Mcp-Session-Id", "session-1")
                self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def _read_request(sock: socket.socket) -> bytes:
    """One HTTP request (head and body) from a client socket."""
    sock.settimeout(5)
    data = b""
    try:
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(65536)
            if not chunk:
                return data
            data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        length = 0
        for line in head.split(b"\r\n")[1:]:
            name, _, value = line.partition(b":")
            if name.strip().lower() == b"content-length":
                length = int(value.strip() or 0)
        while len(body) < length:
            chunk = sock.recv(65536)
            if not chunk:
                break
            body += chunk
        return head + b"\r\n\r\n" + body
    except OSError:
        return data


def http_reply(status: str, body: bytes = b"", content_type: str = "application/json", headers: tuple[str, ...] = (), length: bool = True) -> bytes:
    """Raw response bytes. ``length=False`` leaves the end of the body to the closing connection."""
    lines = [f"HTTP/1.1 {status}", f"Content-Type: {content_type}", *headers]
    if length:
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def event(message: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps(message).encode() + b"\n\n"


class ScriptedServer:
    """Answers every request with the same bytes, then, if asked, keeps the connection open.

    ``reply`` is the raw response, or a function of the raw request returning it. With
    ``trickle``, those bytes are sent every ``interval`` seconds after the reply (an event
    stream kept alive with comments) until the client hangs up, ``seconds`` pass or the
    server is closed. ``requests`` records what arrived.
    """

    def __init__(self, reply: bytes | Callable[[bytes], bytes], trickle: bytes = b"", interval: float = 0.1, seconds: float = 20.0) -> None:
        self.requests: list[bytes] = []
        self.stopping = threading.Event()
        owner = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                request = _read_request(self.request)
                owner.requests.append(request)
                try:
                    self.request.sendall(reply(request) if callable(reply) else reply)
                    deadline = time.monotonic() + seconds
                    while trickle and not owner.stopping.is_set() and time.monotonic() < deadline:
                        time.sleep(interval)
                        self.request.sendall(trickle)
                except OSError:
                    pass  # the client hung up, which is what it should do once it has its answer

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/mcp"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.stopping.set()
        self.server.shutdown()
        self.server.server_close()
