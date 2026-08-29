#!/usr/bin/env python3
"""Offline session child that crashes once to exercise QML cancellation."""

import json
import os
import select
import sys
import time


def emit(value):
    print(json.dumps(value, separators=(",", ":")), flush=True)


def invocation_number():
    state_path = f"/tmp/ep10ctl-quickshell-crash-{os.getppid()}.state"
    try:
        with open(state_path, encoding="ascii") as state:
            number = int(state.read()) + 1
    except (FileNotFoundError, ValueError):
        number = 1
    with open(state_path, "w", encoding="ascii") as state:
        state.write(str(number))
    return number


def session():
    number = invocation_number()
    emit({
        "schema_version": 1,
        "type": "connected",
        "elapsed_seconds": 0.0,
        "connection_generation": 1,
        "device": {"address": "CRASH-MOCK", "name": "crash mock", "connected": True},
    })

    stdin_fd = sys.stdin.buffer.fileno()
    if number == 1:
        # Consume the rapid requests but intentionally emit no results before
        # exiting. The backend must cancel them instead of replaying them.
        readable, _, _ = select.select([stdin_fd], [], [], 1.0)
        if readable:
            os.read(stdin_fd, 65536)
        return 17

    # A restarted child stays alive. Any replay would be an explicit failure
    # event visible to the crash probe.
    while True:
        readable, _, _ = select.select([stdin_fd], [], [], 10.0)
        if not readable:
            continue
        data = os.read(stdin_fd, 65536)
        if not data:
            return 0
        emit({
            "schema_version": 1,
            "type": "error",
            "error": {
                "code": "replayed_request",
                "message": "a request was replayed after the session child exited",
            },
        })


def main(argv):
    if argv != ["session", "--jsonl", "--reconnect", "--forever"]:
        print("unsupported crash mock invocation", file=sys.stderr)
        return 2
    return session()


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except BrokenPipeError:
        raise SystemExit(0)
