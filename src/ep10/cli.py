"""Command line interface for ep10ctl."""

from __future__ import annotations

import argparse
import json
import math
import sys

from .bluetooth import BluetoothError, DeviceInfo, device_info, discover_device
from .device import DeviceIOError, EP10Device, Observation
from .protocol import Packet, hex_bytes
from .session import EP10Session, SessionOutputClosed

COMMAND_CAPTURE_SECONDS = 5.0
COMMAND_LABELS = {"normal": "Normal", "anc": "ANC", "transparency": "Transparency"}
CONFIRMED_NOISE_STATES = frozenset(("ANC", "Transparency"))


class _StructuredArgumentError(Exception):
    pass


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        if getattr(self, "_structured_requested", False):
            raise _StructuredArgumentError(message)
        super().error(message)

    def exit(self, status=0, message=None):
        if getattr(self, "_structured_requested", False):
            raise _StructuredArgumentError("help is not available in structured output")
        super().exit(status, message)

def _positive_seconds(value: str) -> float:
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return seconds


def _parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(prog="ep10ctl", description="Control Baseus Bass EP10 Pro noise modes over direct RFCOMM.")
    parser.add_argument("--device", metavar="MAC", help="Bluetooth MAC address; skips automatic BlueZ discovery")
    parser.add_argument("--debug", action="store_true", help="show transmitted and received bytes in hexadecimal")
    parser.add_argument("--raw", action="store_true", help="watch: print each received socket chunk before framing")
    parser.add_argument("--reconnect", action="store_true", help="watch/session: reconnect after a device closure")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="emit one structured JSON result")
    output.add_argument("--jsonl", action="store_true", help="watch/session: emit structured JSON events")
    parser.add_argument("command", choices=("status", "session", "watch", "normal", "anc", "transparency"))
    duration = parser.add_mutually_exclusive_group()
    duration.add_argument("--seconds", type=_positive_seconds, default=30.0, help="watch/session duration in seconds (default: 30)")
    duration.add_argument("--forever", action="store_true", help="watch/session until interrupted")
    return parser


def _json_emit(payload: dict[str, object]) -> None:
    print(json.dumps(payload, separators=(",", ":")), flush=True)


def _json_error(code: str, message: str, elapsed: float | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 1,
        "type": "error",
        "error": {"code": code, "message": message},
    }
    if elapsed is not None:
        payload["elapsed_seconds"] = round(elapsed, 3)
    return payload


def _device_json(info: DeviceInfo) -> dict[str, object]:
    return {"address": info.address, "name": info.name, "connected": info.connected}


def _json_noise_state(observation: Observation) -> str | None:
    observed = _confirmed_noise_control(observation)
    return observed.lower() if observed != "Unknown" else None


def _json_status(info: DeviceInfo, observation: Observation) -> dict[str, object]:
    left: int | None = None
    right: int | None = None
    case_battery: int | None = None
    for packet in observation.packets:
        if packet.kind == "earbud_battery":
            left_value = packet.values.get("left")
            right_value = packet.values.get("right")
            if isinstance(left_value, int):
                left = left_value
            if isinstance(right_value, int):
                right = right_value
        elif packet.kind == "case_battery":
            case_value = packet.values.get("case")
            if isinstance(case_value, int):
                case_battery = case_value
    return {
        "schema_version": 1,
        "type": "status",
        "device": _device_json(info),
        "observed": {
            "battery": {"left": left, "right": right},
            "case_battery": case_battery,
            "noise_control": _json_noise_state(observation),
        },
    }


def _json_mode(info: DeviceInfo, command: str, observation: Observation) -> dict[str, object]:
    return {
        "schema_version": 1,
        "type": "mode",
        "device": _device_json(info),
        "commanded": {"noise_control": command},
        "observed": {"noise_control": _json_noise_state(observation)},
    }


def _jsonl_packet(packet: Packet, elapsed: float, *, debug: bool) -> None:
    common: dict[str, object] = {"schema_version": 1, "elapsed_seconds": round(elapsed, 3)}
    if packet.kind == "earbud_battery":
        _json_emit({**common, "type": "battery", "left": packet.values["left"], "right": packet.values["right"]})
    elif packet.kind == "case_battery":
        _json_emit({**common, "type": "case_battery", "case": packet.values["case"]})
    elif (
        packet.kind == "noise_control"
        and isinstance(packet.values.get("noise_control"), str)
        and packet.values["noise_control"] in CONFIRMED_NOISE_STATES
    ):
        _json_emit({**common, "type": "noise_control", "noise_control": str(packet.values["noise_control"]).lower()})
    elif debug:
        _json_emit({**common, "type": "unknown", "data_hex": packet.raw.hex(), "complete": True})


def _jsonl_remainder(data: bytes, elapsed: float) -> None:
    _json_emit({
        "schema_version": 1,
        "type": "unknown",
        "elapsed_seconds": round(elapsed, 3),
        "data_hex": data.hex(),
        "complete": False,
    })


def _jsonl_raw(data: bytes, elapsed: float) -> None:
    _json_emit({
        "schema_version": 1,
        "type": "raw",
        "elapsed_seconds": round(elapsed, 3),
        "data_hex": data.hex(),
        "length": len(data),
    })


def _jsonl_connection(info: DeviceInfo, event: str, elapsed: float, *, reconnect: bool) -> None:
    timestamp = round(elapsed, 3)
    if event == "connected":
        _json_emit({"schema_version": 1, "type": "connected", "elapsed_seconds": timestamp, "device": _device_json(info)})
    elif event == "closed":
        _json_emit({
            "schema_version": 1,
            "type": "reset",
            "elapsed_seconds": timestamp,
            "reason": "peer_closed",
            "will_reconnect": reconnect,
        })
    elif event == "reconnecting":
        _json_emit({"schema_version": 1, "type": "reconnecting", "elapsed_seconds": timestamp})
    elif event == "reconnected":
        _json_emit({"schema_version": 1, "type": "reconnected", "elapsed_seconds": timestamp})


def _resolve_device(address: str | None) -> DeviceInfo:
    if not address:
        return discover_device()
    try:
        info = device_info(address)
    except BluetoothError:
        info = None
    return info or DeviceInfo(address, None, None)


def _error_code(exc: Exception) -> str:
    if isinstance(exc, BluetoothError):
        return exc.code if exc.code in {"bluez_unavailable", "device_not_found", "connection_failed"} else "bluez_unavailable"
    if isinstance(exc, DeviceIOError):
        return "io_failed"
    return "internal_error"


def _print_observation(observation: Observation, *, debug: bool, structured: bool = False) -> None:
    if structured:
        for index, packet in enumerate(observation.packets):
            timestamp = observation.packet_timestamps[index] if index < len(observation.packet_timestamps) else 0.0
            _watch_packet(packet, timestamp)
        _watch_remainder(observation)
        return
    if debug and observation.remainder:
        print(f"[{observation.remainder_elapsed:.3f}] RX (unparsed): {hex_bytes(observation.remainder)}", file=sys.stderr)


def _status(info: DeviceInfo, observation: Observation) -> None:
    state: dict[str, object] = {"left": "Unknown", "right": "Unknown", "case": "Unknown", "noise_control": "Unknown"}
    for packet in observation.packets:
        state.update({key: value for key, value in packet.values.items() if key != "noise_control"})
    observed_noise_control = _confirmed_noise_control(observation)
    print(info.name or "Baseus Bass EP10 Pro")
    print(f"Connected: {'yes' if info.connected else 'Unknown'}")
    print(f"Left: {state['left']}%" if isinstance(state['left'], int) else "Left: Unknown")
    print(f"Right: {state['right']}%" if isinstance(state['right'], int) else "Right: Unknown")
    print(f"Case: {state['case']}%" if isinstance(state['case'], int) else "Case: Unknown")
    print(f"Noise Control: {observed_noise_control}")


def _confirmed_noise_control(observation: Observation) -> str:
    observed = "Unknown"
    for packet in observation.packets:
        value = packet.values.get("noise_control")
        if packet.kind == "noise_control" and isinstance(value, str) and value in CONFIRMED_NOISE_STATES:
            observed = value
    return observed


def _watch_packet(packet: Packet, elapsed: float = 0.0) -> None:
    """Print a received complete frame without assigning unconfirmed meaning."""
    print(f"[{elapsed:.3f}] RX: {hex_bytes(packet.raw)}")
    if packet.kind == "earbud_battery":
        print(f"Parsed: Left = {packet.values['left']}%, Right = {packet.values['right']}%")
    elif packet.kind == "case_battery":
        print(f"Parsed: Case = {packet.values['case']}%")
    elif packet.kind == "noise_control" and packet.values.get("noise_control") != "Unknown":
        print(f"Parsed: Noise Control = {packet.values['noise_control']}")
    else:
        print("Parsed: Unknown")


def _print_remainder(data: bytes, elapsed: float) -> None:
    # A byte sequence with no established frame length is not decoded or named.
    if data:
        print(f"[{elapsed:.3f}] RX: {hex_bytes(data)}")
        print("Parsed: Unknown")


def _watch_remainder(observation: Observation) -> None:
    _print_remainder(observation.remainder, observation.remainder_elapsed)


def _watch_raw(data: bytes, elapsed: float) -> None:
    print(f"[{elapsed:.3f}] RAW RX [len={len(data)}]: {hex_bytes(data)}", flush=True)


def _watch_connection(event: str, elapsed: float, *, reconnect: bool) -> None:
    if event == "closed":
        if reconnect:
            print(f"[{elapsed:.3f}] Connection closed/reset by device after {elapsed:.3f} seconds; reconnecting.")
        else:
            print(f"[{elapsed:.3f}] Connection closed/reset by device after {elapsed:.3f} seconds.")
    elif event == "reconnected":
        print(f"[{elapsed:.3f}] Reconnected at {elapsed:.3f} seconds.")


def main(argv: list[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    setattr(
        parser,
        "_structured_requested",
        any(value == "--json" or value.startswith("--json=") or value == "--jsonl" or value.startswith("--jsonl=") for value in values),
    )
    try:
        args = parser.parse_args(values)
    except _StructuredArgumentError as exc:
        _json_emit(_json_error("invalid_arguments", str(exc)))
        return 2

    try:
        if args.forever and args.command not in {"watch", "session"}:
            parser.error("--forever is only valid for watch or session")
    except _StructuredArgumentError as exc:
        _json_emit(_json_error("invalid_arguments", str(exc)))
        return 2

    structured = args.json or args.jsonl
    if args.command == "session" and not args.jsonl:
        try:
            parser.error("session requires --jsonl")
        except _StructuredArgumentError as exc:
            _json_emit(_json_error("invalid_arguments", str(exc)))
            return 2
    if args.json and args.command in {"watch", "session"}:
        _json_emit(_json_error("invalid_arguments", "--json is not valid for watch or session"))
        return 2
    if args.jsonl and args.command not in {"watch", "session"}:
        _json_emit(_json_error("invalid_arguments", "--jsonl is only valid for watch or session"))
        return 2

    last_elapsed: list[float | None] = [None]
    try:
        info = _resolve_device(args.device)
        if args.command == "session":
            EP10Session(
                info,
                duration=None if args.forever else args.seconds,
                reconnect=args.reconnect,
            ).run()
            return 0
        device = EP10Device(info, debug=(lambda line: print(line, file=sys.stderr)) if args.debug else None)
        if args.json:
            if args.command == "status":
                observation = device.observe()
                _json_emit(_json_status(info, observation))
            else:
                observation = device.set_noise_control(args.command, duration=COMMAND_CAPTURE_SECONDS)
                _json_emit(_json_mode(info, args.command, observation))
        elif args.jsonl:
            def connection_event(event: str, elapsed: float) -> None:
                last_elapsed[0] = elapsed
                _jsonl_connection(info, event, elapsed, reconnect=args.reconnect)

            def packet_event(packet: Packet, elapsed: float) -> None:
                last_elapsed[0] = elapsed
                _jsonl_packet(packet, elapsed, debug=args.debug)

            def raw_event(data: bytes, elapsed: float) -> None:
                last_elapsed[0] = elapsed
                _jsonl_raw(data, elapsed)

            def remainder_event(data: bytes, elapsed: float) -> None:
                last_elapsed[0] = elapsed
                _jsonl_remainder(data, elapsed)

            device.observe(
                duration=None if args.forever else args.seconds,
                on_packet_timed=packet_event,
                on_raw=raw_event if args.raw else None,
                on_remainder=remainder_event if args.debug else None,
                on_connection=connection_event,
                reconnect=args.reconnect,
                handle_disconnect=True,
            )
        elif args.command == "status":
            observation = device.observe()
            _print_observation(observation, debug=args.debug)
            _status(info, observation)
        elif args.command == "watch":
            observation = device.observe(
                duration=None if args.forever else args.seconds,
                on_packet_timed=_watch_packet,
                on_raw=_watch_raw if args.raw else None,
                on_remainder=_print_remainder,
                on_connection=lambda event, elapsed: _watch_connection(event, elapsed, reconnect=args.reconnect),
                reconnect=args.reconnect,
                handle_disconnect=True,
            )
        else:
            observation = device.set_noise_control(
                args.command,
                duration=COMMAND_CAPTURE_SECONDS,
                on_packet_timed=_watch_packet if args.debug else None,
                on_remainder=_print_remainder if args.debug else None,
            )
            print(f"Noise Control: {COMMAND_LABELS[args.command]} (commanded; RX confirmation reported separately)")
            observed_noise_control = _confirmed_noise_control(observation)
            if observed_noise_control != "Unknown":
                print(f"Noise Control observed: {observed_noise_control}")
            print(f"Noise Control command sent: {args.command}; observed RX for {COMMAND_CAPTURE_SECONDS:g} seconds")
    except KeyboardInterrupt as exc:
        if structured:
            _json_emit(_json_error("interrupted", str(exc) or "operation interrupted", last_elapsed[0] if args.jsonl else None))
            return 130
        raise
    except SessionOutputClosed:
        return 0
    except (BluetoothError, DeviceIOError, RuntimeError) as exc:
        if structured:
            _json_emit(_json_error(_error_code(exc), str(exc), last_elapsed[0] if args.jsonl else None))
            return 1
        print(f"ep10ctl: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        if structured:
            _json_emit(_json_error("internal_error", str(exc), last_elapsed[0] if args.jsonl else None))
            return 1
        raise
    return 0
