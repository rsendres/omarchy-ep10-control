#!/usr/bin/env python3
"""Deterministic offline stand-in for the structured ep10ctl interface."""

import json
import os
import select
import sys
import time


DEVICE = {
    "address": "MOCK-DEVICE",
    "name": "ep10ctl mock",
    "connected": True,
}


def emit(value):
    print(json.dumps(value, separators=(",", ":")), flush=True)


def emit_watch_prefix():
    emit({"schema_version": 1, "type": "connected", "elapsed_seconds": 0.0, "connection_generation": 1, "device": DEVICE})
    emit({"schema_version": 1, "type": "battery", "elapsed_seconds": 0.0, "connection_generation": 1, "left": 80, "right": 70})
    emit({"schema_version": 1, "type": "case_battery", "elapsed_seconds": 0.0, "connection_generation": 1, "case": 90})


def session_result(request, *, ok, disposition, **fields):
    emit({
        "schema_version": 1,
        "type": "result",
        "request_id": request.get("request_id", ""),
        "ok": ok,
        "disposition": disposition,
        "connection_generation": 1,
        **fields,
    })


def session_invalid(request, message):
    if isinstance(request, dict) and isinstance(request.get("request_id"), str) and request["request_id"]:
        session_result(
            request,
            ok=False,
            disposition="invalid",
            error={"code": "invalid_arguments", "message": message},
        )
    else:
        emit({"schema_version": 1, "type": "error", "error": {"code": "invalid_arguments", "message": message}})


def session():
    emit_watch_prefix()
    noise_at = time.monotonic() + 0.5
    noise_emitted = False
    stdin_fd = sys.stdin.buffer.fileno()
    input_buffer = bytearray()
    discarding_oversized = False

    def handle_line(line):
        try:
            request = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            emit({"schema_version": 1, "type": "error", "error": {"code": "invalid_arguments", "message": "malformed session JSON"}})
            return
        if not isinstance(request, dict):
            session_invalid(request, "session request must be a JSON object")
            return
        if request.get("schema_version") != 1 or isinstance(request.get("schema_version"), bool):
            session_invalid(request, "schema_version must be 1")
            return
        if not isinstance(request.get("request_id"), str) or not request["request_id"]:
            session_invalid(request, "request_id must be a nonempty string")
            return
        if request.get("command") == "get_status" and set(request) == {"schema_version", "request_id", "command"}:
            session_result(
                request,
                ok=True,
                disposition="cached",
                device=DEVICE,
                observed={"battery": {"left": 80, "right": 70}, "case_battery": 90, "noise_control": "anc" if noise_emitted else None},
            )
        elif (
            request.get("command") == "set_noise_control"
            and request.get("noise_control") in {"normal", "anc", "transparency"}
            and set(request) == {"schema_version", "request_id", "command", "noise_control"}
        ):
            session_result(
                request,
                ok=True,
                disposition="sent",
                commanded={"noise_control": request["noise_control"]},
            )
        else:
            session_invalid(request, "invalid session request")

    while True:
        wait = max(0.0, noise_at - time.monotonic()) if not noise_emitted else 10.0
        readable, _, _ = select.select([stdin_fd], [], [], wait)
        if not readable:
            emit({
                "schema_version": 1,
                "type": "noise_control",
                "elapsed_seconds": 0.5,
                "connection_generation": 1,
                "noise_control": "anc",
            })
            noise_emitted = True
            continue
        data = os.read(stdin_fd, 65536)
        if not data:
            if input_buffer and not discarding_oversized:
                handle_line(bytes(input_buffer))
            if not noise_emitted:
                time.sleep(max(0.0, noise_at - time.monotonic()))
                emit({
                    "schema_version": 1,
                    "type": "noise_control",
                    "elapsed_seconds": 0.5,
                    "connection_generation": 1,
                    "noise_control": "anc",
                })
            return
        input_buffer.extend(data)
        while True:
            newline = input_buffer.find(b"\n")
            if newline < 0:
                if len(input_buffer) > 64 * 1024:
                    discarding_oversized = True
                    input_buffer.clear()
                break
            line = bytes(input_buffer[:newline])
            del input_buffer[: newline + 1]
            if discarding_oversized or len(line) > 64 * 1024:
                discarding_oversized = False
                emit({"schema_version": 1, "type": "error", "error": {"code": "invalid_arguments", "message": "session request too large"}})
                continue
            if line.endswith(b"\r"):
                line = line[:-1]
            if line:
                handle_line(line)


def main(argv):
    if argv == ["session", "--jsonl", "--reconnect", "--forever"]:
        session()
        return 0
    print("unsupported mock invocation", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except BrokenPipeError:
        raise SystemExit(0)
