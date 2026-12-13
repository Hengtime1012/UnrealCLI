"""The gateway as an MCP server over stdio: newline-delimited JSON-RPC 2.0 on stdin and stdout.

The client starts ``ucli mcp`` as a child process, writes one JSON-RPC message per line to
its stdin and reads one per line from its stdout. Nothing but those messages ever reaches
stdout: while the server runs, ``sys.stdout`` points at stderr, so a stray ``print``
anywhere in the package lands in the log instead of corrupting the channel. Every log line
goes to stderr.

Both eras of the protocol are served (``docs/clients.md`` has the details):

* the handshake revisions (2025-11-25 back to 2024-11-05): ``initialize`` negotiates the
  version and returns the capabilities, server info and instructions, then
  ``notifications/initialized``;
* the per-request revision (2026-07-28): each request names its version in
  ``params._meta``, ``server/discover`` describes the server, and every result carries
  ``resultType``.

Methods: ``initialize``, ``server/discover``, ``ping``, ``tools/list`` and ``tools/call``.
Everything else is answered "method not found": resources, prompts, completion, logging and
subscriptions are not offered, and the server never sends requests of its own (no sampling,
elicitation or roots), nor progress notifications. A ``notifications/cancelled`` stops the
reply to that request, not the work: an editor call already sent runs to its end.

``tools/call`` runs on worker threads so ``ping`` and ``tools/list`` are answered while a
long editor call is in progress. Malformed input gets a JSON-RPC error, never a crash.
"""

from __future__ import annotations

import json
import sys
import threading
import traceback
from typing import Any, BinaryIO, Callable

from .. import __version__

LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # handshake revisions, newest first
MODERN_VERSIONS = ("2026-07-28",)  # per-request revisions
SUPPORTED_VERSIONS = MODERN_VERSIONS + LEGACY_VERSIONS

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
UNSUPPORTED_PROTOCOL_VERSION = -32022

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

SERVER_INFO = {"name": "unrealcli", "title": "UnrealCLI", "version": __version__}
CAPABILITIES = {"tools": {"listChanged": False}}
LIST_TTL_MS = 60_000  # the list changes when the editor first answers: Unreal's own definitions replace the stand-ins
DEFAULT_WORKERS = 4


class RpcError(Exception):
    """A JSON-RPC error to send back for one request."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _valid_id(value: Any) -> bool:
    return isinstance(value, (str, int)) and not isinstance(value, bool)


class StdioServer:
    """Serves one gateway (``tools()``, ``call()``, ``instructions()``) on a pair of byte streams.

    ``workers`` is how many ``tools/call`` requests may run at once; 0 runs them on the
    reading thread, in order (simpler to reason about, and what the tests mostly use).
    ``drain_seconds`` is how long to wait for calls still running when stdin closes.
    """

    def __init__(
        self,
        gateway: Any,
        stdin: BinaryIO,
        stdout: BinaryIO,
        log: Callable[[str], None] | None = None,
        workers: int = DEFAULT_WORKERS,
        drain_seconds: float = 2.0,
    ) -> None:
        self.gateway = gateway
        self._in = stdin
        self._out = stdout
        self._log_line = log or (lambda _message: None)
        self._workers = max(0, int(workers))
        self._drain_seconds = drain_seconds
        self._write_lock = threading.Lock()
        self._state = threading.Condition()
        self._running = 0
        self._slots = threading.BoundedSemaphore(self._workers) if self._workers else None
        self._canceled: set[Any] = set()
        self._in_flight: set[Any] = set()
        self._broken = False
        self.protocol = ""  # the version negotiated by initialize, if any
        self.client_info: dict[str, Any] = {}

    # -- the loop ------------------------------------------------------------------------------

    def serve(self) -> int:
        """Read messages until stdin closes, then let running calls finish for a moment. Returns 0."""
        while not self._broken:
            try:
                line = self._in.readline()
            except (OSError, ValueError):
                break
            if not line:
                break  # end of input: the client is shutting the server down
            self.handle_line(line)
        self._drain()
        return 0

    def _drain(self) -> None:
        with self._state:
            self._state.wait_for(lambda: self._running == 0, timeout=self._drain_seconds)

    def handle_line(self, line: bytes | str) -> None:
        """Handle one line of input: a request, a notification, or something to reject."""
        text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line)
        text = text.strip().lstrip("\N{BYTE ORDER MARK}")
        if not text:
            return
        try:
            message = json.loads(text)
        except ValueError:
            self._send_error(None, PARSE_ERROR, "Parse error: each line must be one JSON-RPC message")
            return
        if isinstance(message, list):
            self._send_error(None, INVALID_REQUEST, "Invalid request: batches are not supported; send one message per line")
            return
        if not isinstance(message, dict):
            self._send_error(None, INVALID_REQUEST, "Invalid request: a message must be a JSON object")
            return
        method = message.get("method")
        if method is None:
            if "result" in message or "error" in message:
                return  # a response, though this server never sends requests: nothing to do
            self._send_error(message.get("id") if _valid_id(message.get("id")) else None, INVALID_REQUEST, "Invalid request: no method")
            return
        if not isinstance(method, str):
            self._send_error(message.get("id") if _valid_id(message.get("id")) else None, INVALID_REQUEST, "Invalid request: the method must be a string")
            return
        params = message.get("params")
        if "id" not in message:
            self._notification(method, params if isinstance(params, dict) else {})
            return
        request_id = message["id"]
        if not _valid_id(request_id):
            self._send_error(None, INVALID_REQUEST, "Invalid request: the id must be a string or an integer")
            return
        if params is None:
            params = {}
        if not isinstance(params, dict):
            self._send_error(request_id, INVALID_PARAMS, "Invalid params: params must be an object")
            return
        if method == "tools/call" and self._workers:
            self._spawn(request_id, method, params)
        else:
            self._respond(request_id, method, params)

    def _spawn(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        assert self._slots is not None
        self._slots.acquire()  # with every worker busy, reading waits: input is not buffered without bound
        with self._state:
            self._running += 1
            self._in_flight.add(request_id)

        def run() -> None:
            try:
                self._respond(request_id, method, params)
            finally:
                with self._state:
                    self._running -= 1
                    self._state.notify_all()
                self._slots.release()

        threading.Thread(target=run, name=f"ucli-mcp-{request_id}", daemon=True).start()

    # -- notifications -------------------------------------------------------------------------

    def _notification(self, method: str, params: dict[str, Any]) -> None:
        if method == "notifications/cancelled":
            request_id = params.get("requestId")
            if _valid_id(request_id):
                with self._state:
                    if request_id in self._in_flight:
                        self._canceled.add(request_id)  # its reply is dropped; the work itself goes on
            return
        # notifications/initialized and anything else: nothing to do, and never a reply.

    # -- requests ------------------------------------------------------------------------------

    def _respond(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        try:
            result = self.dispatch(method, params)
        except RpcError as error:
            self._send_error(request_id, error.code, error.message, error.data)
        except Exception as error:  # noqa: BLE001 - one bad request must not take the server down
            self._log(f"{method} failed:\n{traceback.format_exc().rstrip()}")
            self._send_error(request_id, INTERNAL_ERROR, f"Internal error: {type(error).__name__}: {error}")
        else:
            self._send({"jsonrpc": "2.0", "id": request_id, "result": result}, request_id)
        finally:
            with self._state:
                self._in_flight.discard(request_id)
                self._canceled.discard(request_id)

    def dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """The result of one request, or an ``RpcError``."""
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        modern = False
        if META_VERSION in meta:
            version = meta.get(META_VERSION)
            if version not in SUPPORTED_VERSIONS:
                raise RpcError(UNSUPPORTED_PROTOCOL_VERSION, "Unsupported protocol version", {"supported": list(SUPPORTED_VERSIONS), "requested": version})
            modern = version in MODERN_VERSIONS
            if modern and not isinstance(meta.get(META_CLIENT_CAPABILITIES), dict):
                raise RpcError(INVALID_PARAMS, f"Invalid params: _meta needs {META_CLIENT_CAPABILITIES}")
        handler = {
            "initialize": self._initialize,
            "server/discover": self._discover,
            "ping": self._ping,
            "tools/list": self._tools_list,
            "tools/call": self._tools_call,
        }.get(method)
        if handler is None:
            raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")
        result = handler(params)
        if modern or method == "server/discover":
            result = {"resultType": "complete", **result}
            result["_meta"] = {**(result.get("_meta") if isinstance(result.get("_meta"), dict) else {}), META_SERVER_INFO: dict(SERVER_INFO)}
            if method == "tools/list":
                result.setdefault("ttlMs", LIST_TTL_MS)
                result.setdefault("cacheScope", "private")
        return result

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        # The requested version when it is one of ours, else the newest handshake revision.
        self.protocol = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
        client = params.get("clientInfo")
        self.client_info = client if isinstance(client, dict) else {}
        self._log(f"client {self.client_info.get('name') or '?'} {self.client_info.get('version') or ''} asked for {requested!r}, using {self.protocol}")
        return {
            "protocolVersion": self.protocol,
            "capabilities": json.loads(json.dumps(CAPABILITIES)),
            "serverInfo": dict(SERVER_INFO),
            "instructions": self.gateway.instructions(),
        }

    def _discover(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "supportedVersions": list(SUPPORTED_VERSIONS),
            "capabilities": json.loads(json.dumps(CAPABILITIES)),
            "instructions": self.gateway.instructions(),
            "ttlMs": LIST_TTL_MS,
            "cacheScope": "private",
        }

    @staticmethod
    def _ping(_params: dict[str, Any]) -> dict[str, Any]:
        return {}

    def _tools_list(self, params: dict[str, Any]) -> dict[str, Any]:
        if params.get("cursor") is not None:
            raise RpcError(INVALID_PARAMS, "Invalid params: unknown cursor (the whole list comes in one page)")
        return {"tools": self.gateway.tools()}

    def _tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        from ..gateway import UnknownTool

        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise RpcError(INVALID_PARAMS, "Invalid params: tools/call needs the tool's name")
        arguments = params.get("arguments")
        if arguments is not None and not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "Invalid params: arguments must be an object")
        try:
            return self.gateway.call(name, arguments or {})
        except UnknownTool:
            raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}") from None

    # -- output --------------------------------------------------------------------------------

    def _send_error(self, request_id: Any, code: int, message: str, data: Any = None) -> None:
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        reply: dict[str, Any] = {"jsonrpc": "2.0"}
        if request_id is not None:
            reply["id"] = request_id  # left out when the request's id could not be read
        reply["error"] = error
        self._send(reply, request_id)

    def _send(self, message: dict[str, Any], request_id: Any = None) -> None:
        try:
            # ASCII only: no character in a line can be read as a line break by any client.
            data = json.dumps(message, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as error:
            data = json.dumps({"jsonrpc": "2.0", "id": request_id, "error": {"code": INTERNAL_ERROR, "message": f"Internal error: the result is not valid JSON ({error})"}})
        payload = (data + "\n").encode("utf-8")
        with self._write_lock:
            if request_id is not None and request_id in self._canceled:
                return  # canceled by the client: it must not get a reply
            try:
                self._out.write(payload)
                self._out.flush()
            except (OSError, ValueError):
                self._broken = True  # the client went away; stop reading too

    def _log(self, message: str) -> None:
        try:
            self._log_line(message)
        except Exception:  # noqa: BLE001
            pass


def stderr_logger(prefix: str = "ucli mcp") -> Callable[[str], None]:
    """One line per message on stderr, never failing."""

    def log(message: str) -> None:
        try:
            sys.stderr.write(f"{prefix}: {message}\n")
            sys.stderr.flush()
        except Exception:  # noqa: BLE001 - a broken stderr must not break the server
            pass

    return log


def serve_stdio(
    gateway: Any,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    log: Callable[[str], None] | None = None,
    workers: int = DEFAULT_WORKERS,
) -> int:
    """Run ``gateway`` as an MCP server on this process's stdin and stdout until stdin closes."""
    log = log or stderr_logger()
    source = stdin if stdin is not None else sys.stdin.buffer
    sink = stdout if stdout is not None else sys.stdout.buffer
    if stdin is None and sys.stdin.isatty():
        log("this is an MCP server for MCP clients, which start it themselves (see https://github.com/Hengtime1012/UnrealCLI/blob/main/docs/clients.md). "
            "It reads one JSON-RPC message per line from stdin; Ctrl+C stops it.")
    saved = sys.stdout
    sys.stdout = sys.stderr  # nothing but MCP messages may reach the real stdout
    try:
        return StdioServer(gateway, source, sink, log=log, workers=workers).serve()
    except KeyboardInterrupt:
        return 0
    finally:
        sys.stdout = saved
        try:
            gateway.close()
        except Exception:  # noqa: BLE001
            pass
