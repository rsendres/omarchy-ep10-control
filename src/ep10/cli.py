"""Command line interface for ep10ctl."""

from __future__ import annotations

import argparse
import sys

from .bluetooth import BluetoothError, DeviceInfo, device_info, discover_device
from .device import EP10Device, Observation
from .protocol import Packet, hex_bytes

COMMAND_CAPTURE_SECONDS = 5.0


def _positive_seconds(value: str) -> float:
    seconds = float(value)
    if seconds <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return seconds


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ep10ctl", description="Control Baseus Bass EP10 Pro noise modes over direct RFCOMM.")
    parser.add_argument("--device", metavar="MAC", help="Bluetooth MAC address; skips automatic BlueZ discovery")
    parser.add_argument("--debug", action="store_true", help="show transmitted and received bytes in hexadecimal")
    parser.add_argument("command", choices=("status", "watch", "normal", "anc", "transparency"))
    parser.add_argument("--seconds", type=_positive_seconds, default=30.0, help="passive watch duration in seconds (default: 30)")
    return parser


def _print_observation(observation: Observation, *, debug: bool) -> None:
    if debug and observation.remainder:
        print(f"RX (unparsed): {hex_bytes(observation.remainder)}", file=sys.stderr)


def _status(info: DeviceInfo, observation: Observation) -> None:
    state: dict[str, object] = {"left": "Unknown", "right": "Unknown", "case": "Unknown", "noise_control": "Unknown"}
    for packet in observation.packets:
        state.update(packet.values)
    print(info.name or "Baseus Bass EP10 Pro")
    print(f"Connected: {'yes' if info.connected else 'Unknown'}")
    print(f"Left: {state['left']}%" if isinstance(state['left'], int) else "Left: Unknown")
    print(f"Right: {state['right']}%" if isinstance(state['right'], int) else "Right: Unknown")
    print(f"Case: {state['case']}%" if isinstance(state['case'], int) else "Case: Unknown")
    print(f"Noise Control: {state['noise_control']}")


def _watch_packet(packet: Packet) -> None:
    """Print a received complete frame without assigning unconfirmed meaning."""
    print(f"RX: {hex_bytes(packet.raw)}")
    if packet.kind == "earbud_battery":
        print(f"Parsed: Left = {packet.values['left']}%, Right = {packet.values['right']}%")
    elif packet.kind == "case_battery":
        print(f"Parsed: Case = {packet.values['case']}%")
    elif packet.kind == "noise_control":
        print(f"Parsed: Noise Control = {packet.values['noise_control']}")
    else:
        print("Parsed: Unknown")


def _watch_remainder(observation: Observation) -> None:
    # A byte sequence with no established frame length is not decoded or named.
    if observation.remainder:
        print(f"RX: {hex_bytes(observation.remainder)}")
        print("Parsed: Unknown")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.device:
            # The explicit address always wins; BlueZ metadata is best-effort so
            # an address can still be used even before BlueZ has cached its name.
            info = device_info(args.device) or DeviceInfo(args.device, args.device, False)
        else:
            info = discover_device()
        device = EP10Device(info, debug=(lambda line: print(line, file=sys.stderr)) if args.debug else None)
        if args.command == "status":
            observation = device.observe()
            _print_observation(observation, debug=args.debug)
            _status(info, observation)
        elif args.command == "watch":
            observation = device.observe(duration=args.seconds, on_packet=_watch_packet)
            _watch_remainder(observation)
        else:
            observation = device.set_noise_control(args.command, duration=COMMAND_CAPTURE_SECONDS)
            _print_observation(observation, debug=args.debug)
            print(f"Noise Control command sent: {args.command}; observed RX for {COMMAND_CAPTURE_SECONDS:g} seconds")
    except (BluetoothError, RuntimeError) as exc:
        print(f"ep10ctl: {exc}", file=sys.stderr)
        return 1
    return 0
