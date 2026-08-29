"""High-level EP10 operations suitable for a future widget as well as the CLI."""

from __future__ import annotations

import select
import socket
import time
from dataclasses import dataclass, field
from typing import Callable

from .bluetooth import DeviceInfo, open_rfcomm
from .protocol import COMMANDS, Packet, split_packets


DebugLog = Callable[[str], None]
PacketLog = Callable[[Packet], None]


@dataclass
class Observation:
    packets: list[Packet] = field(default_factory=list)
    raw_packets: list[bytes] = field(default_factory=list)
    remainder: bytes = b""


class EP10Device:
    def __init__(self, info: DeviceInfo, debug: DebugLog | None = None):
        self.info = info
        self.debug = debug

    def _log(self, prefix: str, data: bytes) -> None:
        if self.debug:
            self.debug(f"{prefix}: {data.hex(' ')}")

    def observe(
        self,
        duration: float = 1.0,
        command: bytes | None = None,
        on_packet: PacketLog | None = None,
    ) -> Observation:
        """Optionally send a known command, then collect spontaneous/response frames."""
        sock = open_rfcomm(self.info.address)
        pending = b""
        result = Observation()
        try:
            if command is not None:
                sock.sendall(command)
                self._log("TX", command)
            deadline = time.monotonic() + duration
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                readable, _, _ = select.select([sock], [], [], remaining)
                if not readable:
                    break
                chunk = sock.recv(1024)
                if not chunk:
                    break
                self._log("RX", chunk)
                pending += chunk
                frames, pending = split_packets(pending)
                result.raw_packets.extend(frames)
                from .protocol import parse_packet
                parsed_packets = [parse_packet(frame) for frame in frames]
                result.packets.extend(parsed_packets)
                if on_packet:
                    for packet in parsed_packets:
                        on_packet(packet)
            result.remainder = pending
            return result
        except OSError as exc:
            raise RuntimeError(f"RFCOMM read/write failed: {exc}") from exc
        finally:
            sock.close()

    def set_noise_control(self, mode: str, duration: float = 5.0) -> Observation:
        """Send one confirmed noise-control command and retain RX for capture."""
        return self.observe(duration=duration, command=COMMANDS[mode])
