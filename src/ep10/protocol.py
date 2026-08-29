"""The small, evidence-based subset of the EP10 SPP protocol."""

from __future__ import annotations

from dataclasses import dataclass

COMMANDS = {
    "normal": bytes.fromhex("ba 34 00 ff"),
    "anc": bytes.fromhex("ba 34 01 68"),
    "transparency": bytes.fromhex("ba 34 02 ff"),
}

_PACKET_LENGTHS = {0x02: 6, 0x27: 4, 0x30: 3, 0x33: 4, 0x34: 3}


@dataclass(frozen=True)
class Packet:
    """An observed SPP packet and only its experimentally known meaning."""

    raw: bytes
    kind: str
    values: dict[str, object]


def hex_bytes(data: bytes) -> str:
    return data.hex(" ")


def split_packets(data: bytes) -> tuple[list[bytes], bytes]:
    """Split known AA response frames; return incomplete data as remainder.

    Unrecognised AA opcodes are deliberately left unparsed rather than assigned a
    speculative layout. `aa 34` has an observed three-byte layout, but its
    semantics remain unknown.
    """
    packets: list[bytes] = []
    offset = 0
    while offset < len(data):
        start = data.find(b"\xaa", offset)
        if start < 0:
            return packets, data[offset:]
        if start > offset:
            offset = start
        if offset + 2 > len(data):
            break
        length = _PACKET_LENGTHS.get(data[offset + 1])
        if length is None:
            # Its layout is unknown.  Once another AA marker arrives, emit the
            # preceding bytes as an unknown sequence and resume parsing there.
            # This avoids an unknown response hiding later, known frames.
            next_marker = data.find(b"\xaa", offset + 1)
            if next_marker < 0:
                return packets, data[offset:]
            packets.append(data[offset:next_marker])
            offset = next_marker
            continue
        if offset + length > len(data):
            break
        packets.append(data[offset : offset + length])
        offset += length
    return packets, data[offset:]


def parse_packet(raw: bytes) -> Packet:
    """Parse only response fields whose meaning is known from experiment."""
    if len(raw) >= 6 and raw[:2] == b"\xaa\x02":
        return Packet(raw, "earbud_battery", {"left": raw[2], "right": raw[4]})
    if len(raw) >= 4 and raw[:2] == b"\xaa\x27":
        return Packet(raw, "case_battery", {"case": raw[2]})
    if len(raw) >= 3 and raw[:2] == b"\xaa\x30":
        return Packet(raw, "unknown", {})
    if len(raw) >= 4 and raw[:2] == b"\xaa\x33":
        # These two state frames are confirmed.  Other combinations, including
        # aa 33 00 ff (the possible normal/off response), remain unknown.
        if raw[2:] == b"\x01\x68":
            return Packet(raw, "noise_control", {"noise_control": "ANC"})
        if raw[2:] == b"\x02\xff":
            return Packet(raw, "noise_control", {"noise_control": "Transparency"})
        return Packet(raw, "unknown", {})
    return Packet(raw, "unknown", {})
