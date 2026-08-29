"""High-level EP10 operations suitable for a future widget as well as the CLI."""

from __future__ import annotations

import select
import socket
import time
from dataclasses import dataclass, field
from typing import Callable

from .bluetooth import BluetoothError, DeviceInfo, open_rfcomm
from .protocol import COMMANDS, Packet, parse_packet, split_packets


DebugLog = Callable[[str], None]
PacketLog = Callable[[Packet], None]
TimedPacketLog = Callable[[Packet, float], None]
RawLog = Callable[[bytes, float], None]
RemainderLog = Callable[[bytes, float], None]
ConnectionLog = Callable[[str, float], None]


class DeviceIOError(RuntimeError):
    """An RFCOMM I/O failure, distinct from programming/runtime failures."""


@dataclass
class Observation:
    packets: list[Packet] = field(default_factory=list)
    raw_packets: list[bytes] = field(default_factory=list)
    remainder: bytes = b""
    packet_timestamps: list[float] = field(default_factory=list)
    remainder_elapsed: float = 0.0
    boundary_remainders: list[tuple[bytes, float]] = field(default_factory=list)
    reconnections: int = 0


class EP10Device:
    def __init__(
        self,
        info: DeviceInfo,
        debug: DebugLog | None = None,
        clock: Callable[[], float] | None = None,
    ):
        self.info = info
        self.debug = debug
        self._clock = clock or time.monotonic

    def _log(self, prefix: str, data: bytes, elapsed: float) -> None:
        if self.debug:
            self.debug(f"[{elapsed:.3f}] {prefix}: {data.hex(' ')}")

    @staticmethod
    def _is_device_closure(exc: BaseException) -> bool:
        cause = exc.__cause__
        return (
            isinstance(exc, ConnectionResetError)
            or getattr(exc, "errno", None) == 104
            or isinstance(cause, ConnectionResetError)
            or getattr(cause, "errno", None) == 104
        )

    def observe(
        self,
        duration: float | None = 1.0,
        command: bytes | None = None,
        on_packet: PacketLog | None = None,
        on_packet_timed: TimedPacketLog | None = None,
        on_raw: RawLog | None = None,
        on_remainder: RemainderLog | None = None,
        on_connection: ConnectionLog | None = None,
        reconnect: bool = False,
        handle_disconnect: bool = False,
    ) -> Observation:
        """Optionally send a known command, then collect spontaneous/response frames.

        Reconnection is intentionally an opt-in passive-capture feature.  A
        reconnect never repeats ``command`` and starts with an empty framing
        buffer so bytes from separate RFCOMM connections cannot be joined.
        """
        sock: socket.socket | None = open_rfcomm(self.info.address)
        pending = b""
        result = Observation()
        try:
            if command is not None:
                try:
                    sock.sendall(command)
                except OSError as exc:
                    raise DeviceIOError(f"RFCOMM read/write failed: {exc}") from exc
            # Keep command capture duration after the confirmed command is sent,
            # matching the original five-second RX window.  Reconnect waits use
            # this same origin and therefore count against the total duration.
            started = self._clock()
            deadline = None if duration is None else started + duration

            def elapsed() -> float:
                return max(0.0, self._clock() - started)

            if command is not None:
                self._log("TX", command, 0.0)
            if on_connection:
                on_connection("connected", 0.0)
            while True:
                if deadline is None:
                    remaining = None
                else:
                    remaining = deadline - self._clock()
                    if remaining <= 0:
                        break
                try:
                    readable, _, _ = select.select([sock], [], [], remaining)
                    if not readable:
                        break
                    chunk = sock.recv(1024)
                    if not chunk:
                        if not handle_disconnect:
                            break
                        self._connection_closed(
                            result,
                            pending,
                            elapsed(),
                            on_remainder=on_remainder,
                            on_connection=on_connection,
                            reconnect=reconnect,
                        )
                        pending = b""
                        sock.close()
                        sock = None
                        sock = self._reconnect(deadline, result, elapsed, on_connection, reconnect)
                        if sock is None:
                            break
                        continue
                    received_at = elapsed()
                    if self.debug:
                        self._log("RX", chunk, received_at)
                    if on_raw:
                        on_raw(chunk, received_at)
                    pending += chunk
                    frames, pending = split_packets(pending)
                    result.raw_packets.extend(frames)
                    parsed_packets = [parse_packet(frame) for frame in frames]
                    result.packets.extend(parsed_packets)
                    result.packet_timestamps.extend([received_at] * len(parsed_packets))
                    if on_packet:
                        for packet in parsed_packets:
                            on_packet(packet)
                    if on_packet_timed:
                        for packet in parsed_packets:
                            on_packet_timed(packet, received_at)
                except (ConnectionResetError, OSError) as exc:
                    if not handle_disconnect or not self._is_device_closure(exc):
                        raise DeviceIOError(f"RFCOMM read/write failed: {exc}") from exc
                    closed_at = elapsed()
                    self._connection_closed(
                        result,
                        pending,
                        closed_at,
                        on_remainder=on_remainder,
                        on_connection=on_connection,
                        reconnect=reconnect,
                    )
                    pending = b""
                    assert sock is not None
                    sock.close()
                    sock = None
                    sock = self._reconnect(deadline, result, elapsed, on_connection, reconnect)
                    if sock is None:
                        break
            result.remainder = pending
            result.remainder_elapsed = elapsed()
            if pending and on_remainder:
                on_remainder(pending, result.remainder_elapsed)
            return result
        finally:
            if sock is not None:
                sock.close()

    def _connection_closed(
        self,
        result: Observation,
        pending: bytes,
        closed_at: float,
        *,
        on_remainder: RemainderLog | None,
        on_connection: ConnectionLog | None,
        reconnect: bool,
    ) -> None:
        result.boundary_remainders.extend([(pending, closed_at)] if pending else [])
        if pending and on_remainder:
            on_remainder(pending, closed_at)
        if on_connection:
            on_connection("closed", closed_at)

    def _reconnect(
        self,
        deadline: float | None,
        result: Observation,
        elapsed: Callable[[], float],
        on_connection: ConnectionLog | None,
        reconnect: bool,
    ) -> socket.socket | None:
        if not reconnect:
            return None
        if on_connection:
            on_connection("reconnecting", elapsed())
        while True:
            if deadline is None:
                time.sleep(1.0)
            else:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    return None
                time.sleep(min(1.0, remaining))
                if deadline - self._clock() <= 0:
                    return None
            try:
                sock = open_rfcomm(self.info.address)
            except (BluetoothError, OSError):
                # Replacement connection failures are transport-level and can
                # be transient (for example ECONNREFUSED while the device is
                # still bringing RFCOMM back).  The next attempt is delayed by
                # the loop's bounded one-second wait.  Programming errors are
                # not caught here and still propagate normally.
                continue
            result.reconnections += 1
            if on_connection:
                on_connection("reconnected", elapsed())
            return sock

    def set_noise_control(
        self,
        mode: str,
        duration: float = 5.0,
        on_packet_timed: TimedPacketLog | None = None,
        on_remainder: RemainderLog | None = None,
    ) -> Observation:
        """Send one confirmed noise-control command and retain RX for capture."""
        return self.observe(
            duration=duration,
            command=COMMANDS[mode],
            on_packet_timed=on_packet_timed,
            on_remainder=on_remainder,
        )
