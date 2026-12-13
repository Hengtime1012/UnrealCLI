"""A small Model Context Protocol client for Unreal Engine's built-in MCP server.

Unreal Engine 5.9 serves MCP over Streamable HTTP (default ``http://127.0.0.1:8000/mcp``).
This client speaks just enough of the protocol to drive it: ``initialize``, ``tools/list``
with paging, ``tools/call`` and session teardown. It uses only the standard library so it
runs on the Python that ships with the engine as well as on a system Python.

It talks to the editor and to nothing else. It never goes through a system proxy, never
follows a redirect (which would carry the session header to another host), refuses an
address off this machine unless the caller allows it, and only accepts a reply that
answers the request it sent. A whole request, an event stream included, runs under one
deadline, and every transport or protocol failure is an ``McpError``.

``UnrealMcp`` adds helpers for the four discovery tools the server registers when its
"tool search" mode is on (the default): ``list_toolsets``, ``describe_toolsets``,
``describe_tools`` and ``call_tool``.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import time
import urllib.parse
from typing import Any, Iterator

DEFAULT_URL = "http://127.0.0.1:8000/mcp"
DEFAULT_PROTOCOL = "2025-11-25"
_CHUNK = 65536


class McpError(RuntimeError):
    """A transport, JSON-RPC or tool-level failure reported by the server."""


def is_loopback(host: str) -> bool:
    """True for ``localhost`` and loopback addresses (127.0.0.0/8 and ::1)."""
    host = (host or "").strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_url(url: str, allow_remote: bool = False) -> urllib.parse.SplitResult:
    """Parse an MCP URL: http(s), and on this machine unless ``allow_remote``.

    The editor's server listens on 127.0.0.1. A URL elsewhere (a typo, a value copied from
    a page) would send the session and the project's tool traffic to another host.
    """
    parts = urllib.parse.urlsplit(str(url or ""))
    try:
        parts.port  # noqa: B018 - raises for a port that is not a number
    except ValueError:
        raise McpError(f"not a valid MCP URL: {url!r}") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise McpError(f"not an http(s) MCP URL: {url!r}")
    if not allow_remote and not is_loopback(parts.hostname):
        raise McpError(f"{url} is not on this machine, and the editor's MCP server listens on 127.0.0.1. To use another host, allow it explicitly (ucli index --allow-remote).")
    return parts


def _answers(value: Any, message: dict[str, Any]) -> bool:
    """Is ``value`` the response to ``message``? (A server request can reuse an id; it has no result.)"""
    return isinstance(value, dict) and value.get("id") == message["id"] and ("result" in value or "error" in value)


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").rstrip("\r")


class _Reply:
    """Reads a response body in pieces as they arrive, under the request's deadline."""

    def __init__(self, response: http.client.HTTPResponse, sock: Any, deadline: float) -> None:
        self.response = response
        # Kept from before the reply: the connection lets go of its socket when the reply
        # says the connection will close, while the reply itself still reads from it.
        self.sock = sock
        self.deadline = deadline
        self.size = 0

    def chunk(self) -> bytes:
        if self.response.isclosed():
            return b""  # the whole body was read, and the reply has already let go of the socket
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the request's deadline passed")
        if self.sock is not None:
            self.sock.settimeout(remaining)
        data = self.response.read1(_CHUNK)
        self.size += len(data)
        return data

    def read_all(self) -> bytes:
        parts = []
        while True:
            data = self.chunk()
            if not data:
                missing = getattr(self.response, "length", None)
                if missing:  # the connection closed before the promised Content-Length
                    raise http.client.IncompleteRead(b"".join(parts), missing)
                return b"".join(parts)
            parts.append(data)

    def lines(self) -> Iterator[str]:
        """The body's lines without their line ends, each as soon as it is complete."""
        pending: list[bytes] = []
        while True:
            data = self.chunk()
            if not data:
                if pending:
                    yield _text(b"".join(pending))
                return
            while data:
                cut = data.find(b"\n")
                if cut < 0:
                    pending.append(data)
                    break
                pending.append(data[:cut])
                yield _text(b"".join(pending))
                pending = []
                data = data[cut + 1:]


class McpClient:
    """JSON-RPC 2.0 over MCP Streamable HTTP: one POST per message, JSON or SSE replies.

    ``timeout`` is the deadline of one whole request, from connecting to the last byte of
    its reply. ``allow_remote`` permits a server that is not on this machine.
    """

    def __init__(
        self,
        url: str = DEFAULT_URL,
        protocol: str = DEFAULT_PROTOCOL,
        timeout: float = 120.0,
        client_name: str = "unrealcli",
        client_version: str = "0",
        allow_remote: bool = False,
    ) -> None:
        self._parts = check_url(url, allow_remote)
        self.url = url
        self.protocol = protocol
        self.timeout = timeout
        self.client_info = {"name": client_name, "version": client_version}
        self.session_id: str | None = None
        self.negotiated_protocol: str | None = None
        self.server_info: dict[str, Any] = {}
        self.instructions: str = ""
        self._next_id = 1
        #: One entry per request: method, HTTP status, milliseconds, request/response bytes.
        self.wire_log: list[dict[str, Any]] = []

    # -- transport ---------------------------------------------------------------------

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        # http.client rather than urllib: nothing here reads HTTP_PROXY or the Windows proxy
        # settings, and nothing follows a redirect.
        kind = http.client.HTTPSConnection if self._parts.scheme == "https" else http.client.HTTPConnection
        return kind(self._parts.hostname, self._parts.port, timeout=timeout)

    def _target(self) -> str:
        return (self._parts.path or "/") + (f"?{self._parts.query}" if self._parts.query else "")

    def _post(self, message: dict[str, Any]) -> dict[str, Any] | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.negotiated_protocol:
            headers["Mcp-Protocol-Version"] = self.negotiated_protocol
        payload = json.dumps(message).encode("utf-8")
        method = message.get("method")
        started = time.monotonic()
        entry: dict[str, Any] = {"method": method, "request_bytes": len(payload)}
        connection = self._connect(self.timeout)
        response = None
        try:
            connection.request("POST", self._target(), body=payload, headers=headers)
            sock = connection.sock
            response = connection.getresponse()
            reply = _Reply(response, sock, started + self.timeout)
            entry["status"] = response.status
            self.session_id = response.getheader("Mcp-Session-Id") or self.session_id
            if not 200 <= response.status < 300:
                body = _text(reply.read_all())
                entry.update(ms=round((time.monotonic() - started) * 1000), response_bytes=reply.size)
                self.wire_log.append(entry)
                moved = " (redirects are not followed)" if 300 <= response.status < 400 else ""
                raise McpError(f"{method}: HTTP {response.status}{moved} {body[:300]}")
            if "id" not in message:
                answer = None  # a notification is acknowledged with 202 and no body
            elif "text/event-stream" in (response.getheader("Content-Type") or "").lower():
                answer = self._response_from_event_stream(reply, message)
            else:
                answer = self._response_from_json(reply.read_all(), message)
            entry.update(ms=round((time.monotonic() - started) * 1000), response_bytes=reply.size)
            self.wire_log.append(entry)
            return answer
        except TimeoutError:
            raise McpError(f"{method}: no complete reply from {self.url} within {self.timeout:g} s") from None
        except http.client.HTTPException as error:
            raise McpError(f"{method}: a broken HTTP reply from {self.url}: {type(error).__name__}: {error}") from None
        except OSError as error:
            raise McpError(f"no MCP server at {self.url}: {type(error).__name__}: {error}") from None
        finally:
            if response is not None:
                response.close()
            connection.close()

    @staticmethod
    def _response_from_json(body: bytes, message: dict[str, Any]) -> dict[str, Any]:
        method = message.get("method")
        text = body.decode("utf-8", errors="replace")
        if not text.strip():
            raise McpError(f"{method}: the server sent an empty reply")
        try:
            value = json.loads(text)
        except ValueError:
            raise McpError(f"{method}: the reply is not JSON, so this is probably not an MCP server: {text[:120]!r}") from None
        if isinstance(value, dict) and "error" in value and value.get("id") is None:
            return value  # a JSON-RPC error the server could not tie to a request
        if not _answers(value, message):
            got = value.get("id") if isinstance(value, dict) else type(value).__name__
            raise McpError(f"{method}: the reply does not answer request {message['id']} (it carries {got!r})")
        return value

    @staticmethod
    def _response_from_event(data: list[str], message: dict[str, Any]) -> dict[str, Any] | None:
        """Our response among one event's data lines, if it is there."""
        if not data:
            return None
        # One JSON message per event is the rule; some servers put one per data line.
        for text in ["\n".join(data), *(data if len(data) > 1 else [])]:
            try:
                value = json.loads(text)
            except ValueError:
                continue
            if _answers(value, message):
                return value
        return None

    def _response_from_event_stream(self, reply: _Reply, message: dict[str, Any]) -> dict[str, Any]:
        """Our response from an SSE stream, returned as soon as it arrives.

        Progress notifications may come first, and a server may keep the stream open after
        the response (keep-alive comments), so the stream is read event by event, never to
        its end.
        """
        data: list[str] = []
        for line in reply.lines():
            if line.startswith("data:"):
                value = line[5:]
                data.append(value[1:] if value.startswith(" ") else value)
            elif not line:  # a blank line ends an event
                answer = self._response_from_event(data, message)
                if answer is not None:
                    return answer
                data = []
            # ": keep-alive" comments and event:, id: and retry: fields carry nothing needed here
        answer = self._response_from_event(data, message)  # a last event with no blank line after it
        if answer is not None:
            return answer
        raise McpError(f"{message.get('method')}: no response with id {message['id']} in the event stream")

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        message = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params or {}}
        self._next_id += 1
        answer = self._post(message) or {}
        if "error" in answer:
            raise McpError(f"{method}: JSON-RPC error {answer['error']}")
        result = answer.get("result")
        if result is None:
            return {}
        if not isinstance(result, dict):
            raise McpError(f"{method}: the result is a {type(result).__name__}, not an object")
        return result

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._post({"jsonrpc": "2.0", "method": method, "params": params or {}})

    # -- protocol ----------------------------------------------------------------------

    def initialize(self) -> dict[str, Any]:
        result = self.request(
            "initialize",
            {"protocolVersion": self.protocol, "capabilities": {}, "clientInfo": self.client_info},
        )
        self.negotiated_protocol = result.get("protocolVersion")
        self.server_info = result.get("serverInfo") or {}
        self.instructions = result.get("instructions") or ""
        self.notify("notifications/initialized")
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(1000):
            page = self.request("tools/list", {"cursor": cursor} if cursor else {})
            listed = page.get("tools")
            if isinstance(listed, list):
                tools.extend(tool for tool in listed if isinstance(tool, dict))
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call a tool and return the raw MCP result (``content``, ``isError``, ...)."""
        return self.request("tools/call", {"name": name, "arguments": arguments or {}})

    def call_text(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        """Call a tool and return its text content, raising if the tool reports an error."""
        result = self.call_tool(name, arguments)
        content = result.get("content")
        blocks = content if isinstance(content, list) else []
        text = "\n".join(str(block.get("text", "")) for block in blocks if isinstance(block, dict) and block.get("type") == "text")
        if result.get("isError"):
            raise McpError(f"{name}: {text[:500]}")
        return text

    def close(self) -> None:
        if not self.session_id:
            return
        connection = self._connect(10)
        try:
            connection.request("DELETE", self._target(), headers={"Mcp-Session-Id": self.session_id})
            connection.getresponse().close()
        except (http.client.HTTPException, OSError):
            pass
        finally:
            connection.close()
        self.session_id = None

    def __enter__(self) -> "McpClient":
        self.initialize()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def wait_for_server(url: str = DEFAULT_URL, seconds: float = 300.0, protocol: str = DEFAULT_PROTOCOL, allow_remote: bool = False) -> bool:
    """Poll until an MCP server answers ``initialize`` at ``url`` (an editor is starting)."""
    check_url(url, allow_remote)  # a refused address fails now, not after the whole wait
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        client = McpClient(url, protocol, timeout=10, allow_remote=allow_remote)
        try:
            client.initialize()
            client.close()
            return True
        except McpError:
            time.sleep(2)
    return False


def wait_for_tools(url: str = DEFAULT_URL, seconds: float = 300.0, protocol: str = DEFAULT_PROTOCOL, allow_remote: bool = False) -> int:
    """Wait until the editor can actually run tools.

    Answering ``initialize`` is not readiness: while the editor is still loading it
    refuses tool calls ("the Unreal Editor is running a slow task"), and toolsets keep
    registering for a few seconds after that. This waits until ``list_toolsets`` works
    and its listing has the same number of bullet lines twice in a row, and returns that
    number. It is a measure of the listing's size, not a count of toolsets: descriptions
    hold bullet lines of their own. Raises ``McpError`` on timeout.
    """
    check_url(url, allow_remote)  # a refused address fails now, not after the whole wait
    deadline = time.monotonic() + seconds
    previous = -1
    last_error = "no answer"
    while time.monotonic() < deadline:
        client = McpClient(url, protocol, timeout=30, allow_remote=allow_remote)
        try:
            client.initialize()
            listing = client.call_text(UnrealMcp.LIST_TOOLSETS, {})
            count = sum(1 for line in listing.splitlines() if line.startswith("- "))
            if count > 0 and count == previous:
                return count
            previous = count
        except McpError as error:
            last_error = str(error)
            previous = -1
        finally:
            client.close()
        time.sleep(2)
    raise McpError(f"the editor at {url} was not ready to run tools within {seconds:g} s ({last_error[:200]})")


class UnrealMcp:
    """Helpers for Unreal's tool-search meta-tools on top of an initialized ``McpClient``."""

    LIST_TOOLSETS = "list_toolsets"
    DESCRIBE_TOOLSETS = "describe_toolsets"
    DESCRIBE_TOOLS = "describe_tools"
    CALL_TOOL = "call_tool"

    def __init__(self, client: McpClient) -> None:
        self.client = client

    def list_toolsets_text(self) -> str:
        return self.client.call_text(self.LIST_TOOLSETS, {})

    def describe_toolsets_text(self, toolset_names: list[str], include_schemas: bool = False) -> str:
        return self.client.call_text(
            self.DESCRIBE_TOOLSETS,
            {"toolset_names": toolset_names, "include_schemas": include_schemas},
        )

    def describe_tools_text(self, tool_names: list[str]) -> str:
        return self.client.call_text(self.DESCRIBE_TOOLS, {"tool_names": tool_names})

    def call(self, toolset_name: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch a toolset tool through ``call_tool`` and return the raw MCP result."""
        return self.client.call_tool(
            self.CALL_TOOL,
            {"toolset_name": toolset_name, "tool_name": tool_name, "arguments": arguments or {}},
        )
