"""Persistent, single-owner JSONL session for frontend clients."""

from __future__ import annotations

import json
import errno
import os
import select
import socket
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

from .bluetooth import BluetoothError, DeviceInfo, RFCOMM_CHANNEL
from .protocol import COMMANDS, Packet, parse_packet, split_packets


SessionEmit = Callable[[dict[str, object]], None]
SessionClock = Callable[[], float]
SessionOpen = Callable[[str], Any]
SessionSelect = Callable[..., tuple[list[Any], list[Any], list[Any]]]

MAX_REQUEST_LINE = 64 * 1024
RECONNECT_MIN_DELAY = 1.0
RECONNECT_MAX_DELAY = 30.0
CONNECT_TIMEOUT = 5.0
KNOWN_NOISE_MODES = frozenset(("normal", "anc", "transparency"))
CONNECT_IN_PROGRESS = frozenset((errno.EINPROGRESS, errno.EALREADY, errno.EWOULDBLOCK, errno.EINTR))
RECOVERABLE_SOCKET_ERRORS = frozenset((errno.EPIPE, errno.ENOTCONN, errno.ECONNABORTED, errno.ECONNRESET))


class SessionOutputClosed(RuntimeError):
    """The frontend closed stdout; the session should terminate quietly."""


@dataclass
class _Cache:
    left: int | None = None
    right: int | None = None
    case: int | None = None
    noise_control: str | None = None


@dataclass
class _PendingWrite:
    request_id: str
    mode: str
    data: bytes
    offset: int = 0


def _default_emit(payload: dict[str, object]) -> None:
    try:
        print(json.dumps(payload, separators=(",", ":")), flush=True)
    except BrokenPipeError as exc:
        raise SessionOutputClosed from exc


class EP10Session:
    """Own one RFCOMM socket while multiplexing passive RX and JSONL stdin."""

    def __init__(
        self,
        info: DeviceInfo,
        *,
        duration: float | None = None,
        reconnect: bool = False,
        stdin_fd: int | None = None,
        emit: SessionEmit | None = None,
        clock: SessionClock | None = None,
        opener: SessionOpen | None = None,
        socket_factory: Callable[[], Any] | None = None,
        selector: SessionSelect | None = None,
        sleeper: Callable[[float], None] | None = None,
    ):
        self.info = info
        self.duration = duration
        self.reconnect = reconnect
        self.stdin_fd = stdin_fd
        self.emit = emit or _default_emit
        self.clock = clock or time.monotonic
        self.socket_factory = socket_factory or (lambda: socket.socket(
            socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM
        ))
        self.opener = opener
        self.selector = selector or select.select
        self.sleeper = sleeper or time.sleep

        self.socket: Any | None = None
        self.connecting_socket: Any | None = None
        self._connect_deadline: float | None = None
        self._connecting_replacement = False
        self.connection_generation = 0
        self.cache = _Cache()
        self._framing = b""
        self._stdin = bytearray()
        self._discarding_oversized = False
        self._started = 0.0
        self._next_reconnect = 0.0
        self._reconnect_delay = RECONNECT_MIN_DELAY
        self._stopping = False
        self._output: list[_PendingWrite] = []

    def _elapsed(self) -> float:
        return max(0.0, self.clock() - self._started)

    def _emit(self, payload: dict[str, object]) -> None:
        if self._stopping:
            return
        try:
            self.emit(payload)
        except (BrokenPipeError, SessionOutputClosed):
            self._stopping = True
            raise SessionOutputClosed

    def _event(self, event_type: str, **fields: object) -> None:
        self._emit({
            "schema_version": 1,
            "type": event_type,
            "elapsed_seconds": round(self._elapsed(), 3),
            "connection_generation": self.connection_generation,
            **fields,
        })

    def _error(self, code: str, message: str, request_id: str | None = None) -> None:
        payload: dict[str, object] = {
            "schema_version": 1,
            "type": "error",
            "elapsed_seconds": round(self._elapsed(), 3),
            "error": {"code": code, "message": message},
        }
        if request_id is not None:
            payload["request_id"] = request_id
        if self.connection_generation:
            payload["connection_generation"] = self.connection_generation
        self._emit(payload)

    def _device(self, connected: bool) -> dict[str, object]:
        return {
            "address": self.info.address,
            "name": self.info.name,
            "connected": connected,
        }

    def _clear_cache(self) -> None:
        self.cache = _Cache()
        self._framing = b""

    def _close_socket(self) -> None:
        sockets = []
        if self.socket is not None:
            sockets.append(self.socket)
        if self.connecting_socket is not None and self.connecting_socket not in sockets:
            sockets.append(self.connecting_socket)
        self.socket = None
        self.connecting_socket = None
        self._connect_deadline = None
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass

    def _schedule_reconnect(self) -> None:
        self._next_reconnect = self.clock() + self._reconnect_delay
        self._reconnect_delay = min(RECONNECT_MAX_DELAY, self._reconnect_delay * 2.0)

    def _connection_failed(self, message: str, sock: Any | None = None) -> None:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if self.connecting_socket is sock:
            self.connecting_socket = None
            self._connect_deadline = None
        self._error("connection_failed", message)
        if self.reconnect:
            self._schedule_reconnect()

    def _connected(self, sock: Any, *, replacement: bool) -> None:
        self.connecting_socket = None
        self._connect_deadline = None
        self.socket = sock
        self.connection_generation += 1
        self._clear_cache()
        self._reconnect_delay = RECONNECT_MIN_DELAY
        self._next_reconnect = 0.0
        event = "reconnected" if replacement else "connected"
        self._event(event, device=self._device(True))

    def _begin_connect(self, *, replacement: bool) -> None:
        if self.socket is not None or self.connecting_socket is not None:
            return
        sock: Any | None = None
        try:
            if self.opener is not None:
                sock = self.opener(self.info.address)
            else:
                sock = self.socket_factory()
            assert sock is not None
            sock.setblocking(False)
            result = sock.connect_ex((self.info.address, RFCOMM_CHANNEL))
        except (BluetoothError, OSError) as exc:
            self._connection_failed(str(exc), sock)
            return

        if result == 0 or result == errno.EISCONN:
            self._connected(sock, replacement=replacement)
        elif result in CONNECT_IN_PROGRESS:
            self.connecting_socket = sock
            self._connect_deadline = self.clock() + CONNECT_TIMEOUT
            self._connecting_replacement = replacement
        else:
            self._connection_failed(os.strerror(result), sock)

    def _finish_connect(self) -> None:
        sock = self.connecting_socket
        if sock is None:
            return
        try:
            error = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        except OSError as exc:
            self._connection_failed(str(exc), sock)
            return
        if error:
            self._connection_failed(os.strerror(error), sock)
            return
        self._connected(sock, replacement=self._connecting_replacement)

    def _fail_output(self, error_code: str = "connection_lost") -> None:
        pending = self._output
        self._output = []
        for item in pending:
            if item.offset:
                disposition = "delivery_unknown"
                message = "connection failed after part of the command was written"
            else:
                disposition = "connection_lost_not_sent"
                message = "connection was lost before the command was written"
            self._result(
                item.request_id,
                ok=False,
                disposition=disposition,
                error={"code": error_code, "message": message},
            )

    def _reset_connection(self, reason: str = "peer_closed") -> None:
        # The old socket is closed before any future replacement can be opened.
        self._close_socket()
        self._fail_output()
        self._clear_cache()
        self._event("reset", reason=reason, will_reconnect=self.reconnect)
        if self.reconnect:
            self._event("reconnecting")
            self._schedule_reconnect()
        else:
            self._next_reconnect = 0.0
    @staticmethod
    def _is_recoverable_socket_error(exc: BaseException) -> bool:
        cause = exc.__cause__
        return (
            isinstance(exc, ConnectionResetError)
            or getattr(exc, "errno", None) in RECOVERABLE_SOCKET_ERRORS
            or isinstance(cause, ConnectionResetError)
            or getattr(cause, "errno", None) in RECOVERABLE_SOCKET_ERRORS
        )

    def _handle_packet(self, packet: Packet) -> None:
        if packet.kind == "earbud_battery":
            left = packet.values.get("left")
            right = packet.values.get("right")
            self.cache.left = left if isinstance(left, int) else None
            self.cache.right = right if isinstance(right, int) else None
            self._event("battery", left=self.cache.left, right=self.cache.right)
        elif packet.kind == "case_battery":
            case = packet.values.get("case")
            self.cache.case = case if isinstance(case, int) else None
            self._event("case_battery", case=self.cache.case)
        elif packet.kind == "noise_control":
            mode = packet.values.get("noise_control")
            if isinstance(mode, str) and mode in {"ANC", "Transparency"}:
                self.cache.noise_control = mode.lower()
                self._event("noise_control", noise_control=self.cache.noise_control)

    def _read_socket(self) -> None:
        sock = self.socket
        if sock is None:
            return
        try:
            chunk = sock.recv(1024)
        except (ConnectionResetError, OSError) as exc:
            if getattr(exc, "errno", None) in {errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR}:
                return
            if self._is_recoverable_socket_error(exc):
                self._reset_connection()
            else:
                self._fail_output("io_failed")
                self._error("io_failed", str(exc))
                self._close_socket()
                self._stopping = True
            return
        if not chunk:
            self._reset_connection()
            return
        self._framing += chunk
        frames, self._framing = split_packets(self._framing)
        for frame in frames:
            self._handle_packet(parse_packet(frame))

    def _result(self, request_id: str, *, ok: bool, disposition: str, **fields: object) -> None:
        self._emit({
            "schema_version": 1,
            "type": "result",
            "request_id": request_id,
            "ok": ok,
            "disposition": disposition,
            "connection_generation": self.connection_generation or None,
            **fields,
        })

    def _flush_output(self) -> None:
        sock = self.socket
        if sock is None:
            return
        while self._output and self.socket is sock:
            item = self._output[0]
            try:
                written = sock.send(item.data[item.offset:])
            except (BlockingIOError, InterruptedError):
                return
            except OSError as exc:
                if getattr(exc, "errno", None) in {errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR}:
                    return
                self._fail_output("io_failed")
                if self._is_recoverable_socket_error(exc):
                    self._reset_connection("send_failed")
                else:
                    self._error("io_failed", str(exc))
                    self._close_socket()
                    self._stopping = True
                return
            if not isinstance(written, int) or written <= 0:
                exc = OSError(errno.EPIPE, "socket write made no progress")
                self._fail_output("io_failed")
                self._reset_connection("send_failed")
                return
            item.offset += written
            if item.offset == len(item.data):
                self._output.pop(0)
                self._result(
                    item.request_id,
                    ok=True,
                    disposition="sent",
                    commanded={"noise_control": item.mode},
                )

    def _status_result(self, request_id: str) -> None:
        connected = self.socket is not None
        self._result(
            request_id,
            ok=True,
            disposition="cached",
            device=self._device(connected),
            observed={
                "battery": {"left": self.cache.left, "right": self.cache.right},
                "case_battery": self.cache.case,
                "noise_control": self.cache.noise_control,
            },
        )

    def _validate_request(self, request: object) -> tuple[str, str, str | None] | None:
        if not isinstance(request, dict):
            self._error("invalid_arguments", "session request must be a JSON object")
            return None
        request_id = request.get("request_id")
        valid_request_id = request_id if isinstance(request_id, str) and request_id else None
        if request.get("schema_version") != 1 or isinstance(request.get("schema_version"), bool):
            self._validation_failure(valid_request_id, "schema_version must be 1")
            return None
        if not isinstance(request_id, str) or not request_id:
            self._error("invalid_arguments", "request_id must be a nonempty string")
            return None
        command = request.get("command")
        if command == "get_status" and set(request) == {"schema_version", "request_id", "command"}:
            return request_id, command, None
        mode = request.get("noise_control")
        if (
            command == "set_noise_control"
            and isinstance(mode, str)
            and mode in KNOWN_NOISE_MODES
            and set(request) == {"schema_version", "request_id", "command", "noise_control"}
        ):
            return request_id, command, mode
        self._validation_failure(request_id, "unsupported session request")
        return None

    def _validation_failure(self, request_id: str | None, message: str) -> None:
        if request_id is None:
            self._error("invalid_arguments", message)
        else:
            self._result(
                request_id,
                ok=False,
                disposition="invalid",
                error={"code": "invalid_arguments", "message": message},
            )

    def _handle_request(self, raw: bytes) -> None:
        try:
            request = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error("invalid_arguments", f"malformed session JSON: {exc}")
            return
        validated = self._validate_request(request)
        if validated is None:
            return
        request_id, command, mode = validated
        if command == "get_status":
            self._status_result(request_id)
            return
        if self.socket is None:
            self._result(
                request_id,
                ok=False,
                disposition="disconnected",
                error={"code": "not_connected", "message": "device is not connected"},
            )
            return
        assert mode is not None
        self._output.append(_PendingWrite(request_id, mode, COMMANDS[mode]))

    def _consume_stdin(self, data: bytes) -> None:
        self._stdin.extend(data)
        while True:
            newline = self._stdin.find(b"\n")
            if newline < 0:
                if len(self._stdin) > MAX_REQUEST_LINE:
                    self._discarding_oversized = True
                    self._stdin.clear()
                return
            line = bytes(self._stdin[:newline])
            del self._stdin[: newline + 1]
            if self._discarding_oversized or len(line) > MAX_REQUEST_LINE:
                self._discarding_oversized = False
                self._error("invalid_arguments", f"session request exceeds {MAX_REQUEST_LINE} bytes")
                continue
            if line.endswith(b"\r"):
                line = line[:-1]
            if line:
                self._handle_request(line)

    def _read_stdin(self, stdin_fd: int) -> bool:
        try:
            data = os.read(stdin_fd, 65536)
        except OSError:
            return False
        if not data:
            if self._stdin and not self._discarding_oversized:
                self._handle_request(bytes(self._stdin))
            return False
        self._consume_stdin(data)
        return True

    def _drain_ready_stdin(self, stdin_fd: int) -> bool:
        """Drain already-readable input before changing connection state."""
        while True:
            readable, _, _ = self.selector([stdin_fd], [], [], 0.0)
            if stdin_fd not in readable:
                return True
            if not self._read_stdin(stdin_fd):
                return False

    def run(self) -> int:
        self._started = self.clock()
        deadline = None if self.duration is None else self._started + self.duration
        stdin_fd = self.stdin_fd
        if stdin_fd is None:
            stdin_fd = sys.stdin.buffer.fileno()

        try:
            # A request that was already available before the first connect is
            # a disconnected request, never a request for the new generation.
            if not self._drain_ready_stdin(stdin_fd):
                return 0
            self._begin_connect(replacement=False)
            while not self._stopping:
                now = self.clock()
                if deadline is not None and now >= deadline:
                    break
                if self.connecting_socket is not None and self._connect_deadline is not None and now >= self._connect_deadline:
                    self._connection_failed("RFCOMM connection attempt timed out", self.connecting_socket)
                    now = self.clock()
                if (
                    self.socket is None
                    and self.connecting_socket is None
                    and self.reconnect
                    and now >= self._next_reconnect
                ):
                    # Backoff expiry is a connection transition too: drain
                    # input while still disconnected before opening a socket.
                    if not self._drain_ready_stdin(stdin_fd):
                        break
                    self._begin_connect(replacement=self.connection_generation > 0)
                    now = self.clock()

                watched: list[Any] = [stdin_fd]
                writable: list[Any] = []
                exceptional: list[Any] = []
                if self.socket is not None:
                    watched.insert(0, self.socket)
                    exceptional.append(self.socket)
                    if self._output:
                        writable.append(self.socket)
                elif self.connecting_socket is not None:
                    writable.append(self.connecting_socket)
                    exceptional.append(self.connecting_socket)
                timeout: float | None = None
                if deadline is not None:
                    timeout = max(0.0, deadline - now)
                if self.connecting_socket is not None and self._connect_deadline is not None:
                    connect_wait = max(0.0, self._connect_deadline - now)
                    timeout = connect_wait if timeout is None else min(timeout, connect_wait)
                if self.socket is None and self.connecting_socket is None and self.reconnect:
                    retry_wait = max(0.0, self._next_reconnect - now)
                    timeout = retry_wait if timeout is None else min(timeout, retry_wait)

                readable, ready_writable, ready_exceptional = self.selector(watched, writable, exceptional, timeout)
                stdin_processed = False
                if self.connecting_socket is not None and stdin_fd in readable:
                    # A simultaneous stdin/connect readiness event is ordered
                    # in favor of stdin, while the socket is still connecting.
                    stdin_processed = True
                    if not self._read_stdin(stdin_fd) or not self._drain_ready_stdin(stdin_fd):
                        break
                if self.connecting_socket is not None and (
                    self.connecting_socket in ready_writable or self.connecting_socket in ready_exceptional
                ):
                    self._finish_connect()
                # Process socket closure first when both descriptors are ready,
                # so a request cannot write onto a generation already reset.
                if self.socket is not None and self.socket in readable:
                    self._read_socket()
                if self.socket is not None and self.socket in ready_exceptional:
                    if self._is_recoverable_socket_error(OSError(errno.ECONNABORTED, "socket exception")):
                        self._reset_connection("socket_exception")
                    else:
                        self._fail_output("io_failed")
                        self._error("io_failed", "socket exception")
                        self._close_socket()
                        self._stopping = True
                if self.socket is not None and self.socket in ready_writable:
                    self._flush_output()
                if (
                    not stdin_processed
                    and
                    self.connecting_socket is None
                    and stdin_fd in readable
                    and not self._read_stdin(stdin_fd)
                ):
                    break
        finally:
            self._close_socket()
        return 0
