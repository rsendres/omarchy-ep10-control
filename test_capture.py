import io
import json
import errno
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from src.ep10.cli import _parser, _print_observation, _status, _watch_connection, _watch_raw, main
from src.ep10.device import DeviceIOError, EP10Device, Observation
from src.ep10.session import EP10Session, SessionOutputClosed
from src.ep10.protocol import COMMANDS, Packet, parse_packet
from src.ep10.bluetooth import BluetoothError, DeviceInfo


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FakeSocket:
    def __init__(self, actions):
        self.actions = list(actions)
        self.sent = []
        self.closed = False

    def sendall(self, data):
        self.sent.append(data)

    def recv(self, _size):
        action = self.actions.pop(0)
        if isinstance(action, BaseException):
            raise action
        return action

    def close(self):
        self.closed = True


class FakeSessionSocket(FakeSocket):
    def fileno(self):
        return 900 + id(self) % 100

    def setblocking(self, _flag):
        pass

    def connect_ex(self, _address) -> int:
        return 0

    def getsockopt(self, _level, _option) -> int:
        return 0

    def send(self, data):
        self.sent.append(bytes(data))
        return len(data)


class PendingSessionSocket(FakeSessionSocket):
    def __init__(self, connect_result=errno.EINPROGRESS, socket_error=0):
        super().__init__([])
        self.connect_result = connect_result
        self.socket_error = socket_error
        self.blocking = None

    def setblocking(self, flag):
        self.blocking = flag

    def connect_ex(self, _address):
        return self.connect_result

    def getsockopt(self, _level, _option):
        return self.socket_error


class ScriptedSendSessionSocket(FakeSessionSocket):
    def __init__(self, script):
        super().__init__([])
        self.script = list(script)

    def send(self, data):
        action = self.script.pop(0)
        if isinstance(action, BaseException):
            raise action
        count = min(action, len(data))
        self.sent.append(bytes(data[:count]))
        return count


class SessionClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class CaptureOutputTests(unittest.TestCase):
    def _run_json(self, arguments, *, observation=None, error=None):
        info = DeviceInfo("AA", None, None)
        fake_device = Mock()
        if error is not None:
            fake_device.observe.side_effect = error
            fake_device.set_noise_control.side_effect = error
        else:
            fake_device.observe.return_value = observation or Observation()
            fake_device.set_noise_control.return_value = observation or Observation()
        output = io.StringIO()
        with patch("src.ep10.cli._resolve_device", return_value=info), patch(
            "src.ep10.cli.EP10Device", return_value=fake_device
        ), redirect_stdout(output):
            result = main(arguments)
        lines = output.getvalue().splitlines()
        return result, [json.loads(line) for line in lines], output.getvalue()

    def test_watch_parser_defaults_to_thirty_seconds(self):
        args = _parser().parse_args(["watch"])
        self.assertEqual(args.seconds, 30.0)
        self.assertFalse(args.forever)
        args = _parser().parse_args(["watch", "--raw", "--reconnect"])
        self.assertTrue(args.raw)
        self.assertTrue(args.reconnect)
        args = _parser().parse_args(["watch", "--forever"])
        self.assertTrue(args.forever)
        self.assertEqual(args.seconds, 30.0)

    def test_forever_and_seconds_are_structured_parser_errors(self):
        result, objects, _ = self._run_json(["--jsonl", "watch", "--forever", "--seconds", "1"])
        self.assertEqual(result, 2)
        self.assertEqual(objects[0]["error"]["code"], "invalid_arguments")

        result, objects, _ = self._run_json(["--json", "status", "--forever"])
        self.assertEqual(result, 2)
        self.assertEqual(objects[0]["error"]["code"], "invalid_arguments")

    def test_forever_non_watch_uses_ordinary_parser_error(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            main(["status", "--forever"])
        self.assertEqual(raised.exception.code, 2)

    def test_session_requires_jsonl_and_rejects_json(self):
        result, objects, _ = self._run_json(["--json", "session"])
        self.assertEqual(result, 2)
        self.assertEqual(objects[0]["error"]["code"], "invalid_arguments")

        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            main(["session"])
        self.assertEqual(raised.exception.code, 2)

    def test_forever_watch_dispatches_none_duration(self):
        info = DeviceInfo("AA", None, None)
        fake_device = Mock()
        fake_device.observe.return_value = Observation()
        with patch("src.ep10.cli._resolve_device", return_value=info), patch(
            "src.ep10.cli.EP10Device", return_value=fake_device
        ):
            result = main(["--jsonl", "watch", "--forever"])

        self.assertEqual(result, 0)
        self.assertIsNone(fake_device.observe.call_args.kwargs["duration"])

    def test_exact_session_invocation_dispatches_without_ep10_device(self):
        info = DeviceInfo("AA", None, None)
        with patch("src.ep10.cli._resolve_device", return_value=info), patch(
            "src.ep10.cli.EP10Session"
        ) as session_type, patch("src.ep10.cli.EP10Device") as device_type:
            result = main(["session", "--jsonl", "--reconnect", "--forever"])

        self.assertEqual(result, 0)
        session_type.assert_called_once_with(info, duration=None, reconnect=True)
        session_type.return_value.run.assert_called_once_with()
        device_type.assert_not_called()

    def test_structured_capture_prints_known_unknown_and_remainder(self):
        observation = Observation(
            packets=[
                Packet(b"\xaa\x02\x14\x00\x19\x00", "earbud_battery", {"left": 20, "right": 25}),
                Packet(b"\xaa\x33\x00\x00", "noise_control", {"noise_control": "Unknown"}),
            ],
            remainder=b"\xaa\xff",
        )
        output = io.StringIO()
        with redirect_stdout(output):
            _print_observation(observation, debug=True, structured=True)
        self.assertEqual(
            output.getvalue(),
            "[0.000] RX: aa 02 14 00 19 00\n"
            "Parsed: Left = 20%, Right = 25%\n"
            "[0.000] RX: aa 33 00 00\n"
            "Parsed: Unknown\n"
            "[0.000] RX: aa ff\n"
            "Parsed: Unknown\n",
        )

    def test_unknown_observations_keep_known_only_semantics(self):
        for raw in (b"\xaa\x34\x01", b"\xaa\x30\x01", b"\xaa\x80\x01", b"\xaa\x33\x00\xff"):
            packet = parse_packet(raw)
            self.assertEqual(packet.kind, "unknown")
            output = io.StringIO()
            with redirect_stdout(output):
                _print_observation(Observation(packets=[packet]), debug=True, structured=True)
            self.assertIn("Parsed: Unknown\n", output.getvalue())

    def test_confirmed_noise_control_and_battery_values(self):
        anc = parse_packet(b"\xaa\x33\x01\x68")
        transparency = parse_packet(b"\xaa\x33\x02\xff")
        battery = parse_packet(b"\xaa\x02\x50\x00\x46\x00")
        self.assertEqual(anc.kind, "noise_control")
        self.assertEqual(anc.values, {"noise_control": "ANC"})
        self.assertEqual(transparency.kind, "noise_control")
        self.assertEqual(transparency.values, {"noise_control": "Transparency"})
        self.assertEqual(battery.values, {"left": 80, "right": 70})

    def test_structured_output_for_both_confirmed_noise_modes(self):
        observation = Observation(
            packets=[parse_packet(b"\xaa\x33\x01\x68"), parse_packet(b"\xaa\x33\x02\xff")],
        )
        output = io.StringIO()
        with redirect_stdout(output):
            _print_observation(observation, debug=True, structured=True)
        self.assertEqual(
            output.getvalue(),
            "[0.000] RX: aa 33 01 68\n"
            "Parsed: Noise Control = ANC\n"
            "[0.000] RX: aa 33 02 ff\n"
            "Parsed: Noise Control = Transparency\n",
        )

    def test_raw_format_is_timestamped_and_length_prefixed(self):
        output = io.StringIO()
        with redirect_stdout(output):
            _watch_raw(b"\xaa\x34\x01", 1.25)
        self.assertEqual(output.getvalue(), "[1.250] RAW RX [len=3]: aa 34 01\n")

    def test_connection_messages_include_elapsed_seconds(self):
        output = io.StringIO()
        with redirect_stdout(output):
            _watch_connection("closed", 1.25, reconnect=True)
            _watch_connection("reconnected", 2.25, reconnect=True)
        self.assertEqual(
            output.getvalue(),
            "[1.250] Connection closed/reset by device after 1.250 seconds; reconnecting.\n"
            "[2.250] Reconnected at 2.250 seconds.\n",
        )

    def test_json_status_uses_null_for_absent_observations(self):
        result, objects, output = self._run_json(["--json", "status"])
        self.assertEqual(result, 0)
        self.assertEqual(len(objects), 1)
        self.assertEqual(objects[0]["schema_version"], 1)
        self.assertIsNone(objects[0]["observed"]["noise_control"])
        self.assertEqual(objects[0]["device"], {"address": "AA", "name": None, "connected": None})
        self.assertEqual(output.count("\n"), 1)

    def test_json_normal_command_keeps_commanded_state_distinct(self):
        result, objects, _ = self._run_json(["--json", "normal"])
        self.assertEqual(result, 0)
        self.assertEqual(objects[0]["type"], "mode")
        self.assertEqual(objects[0]["commanded"]["noise_control"], "normal")
        self.assertIsNone(objects[0]["observed"]["noise_control"])

    def test_json_anc_command_reports_observed_anc_separately(self):
        observation = Observation(packets=[parse_packet(b"\xaa\x33\x01\x68")])
        result, objects, _ = self._run_json(["--json", "anc"], observation=observation)
        self.assertEqual(result, 0)
        self.assertEqual(objects[0]["commanded"], {"noise_control": "anc"})
        self.assertEqual(objects[0]["observed"], {"noise_control": "anc"})

    def test_json_status_reports_confirmed_transparency(self):
        observation = Observation(packets=[parse_packet(b"\xaa\x33\x02\xff")])
        result, objects, _ = self._run_json(["--json", "status"], observation=observation)
        self.assertEqual(result, 0)
        self.assertEqual(objects[0]["observed"]["noise_control"], "transparency")

    def test_structured_errors_have_stable_codes_and_exit_status(self):
        result, objects, _ = self._run_json(["--json", "status"], error=BluetoothError("unavailable", "bluez_unavailable"))
        self.assertEqual(result, 1)
        self.assertEqual(objects[0]["error"]["code"], "bluez_unavailable")

        result, objects, _ = self._run_json(["--json", "status"], error=DeviceIOError("read failed"))
        self.assertEqual(result, 1)
        self.assertEqual(objects[0]["error"]["code"], "io_failed")

        result, objects, output = self._run_json(["--json", "watch"])
        self.assertEqual(result, 2)
        self.assertEqual(objects[0]["error"]["code"], "invalid_arguments")
        self.assertEqual(output.count("\n"), 1)

        result, objects, output = self._run_json(["--jsonl", "status"])
        self.assertEqual(result, 2)
        self.assertEqual(objects[0]["error"]["code"], "invalid_arguments")
        self.assertEqual(output.count("\n"), 1)

        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            result = main(["--json", "status", "--seconds", "nan"])
        self.assertEqual(result, 2)
        parser_error = json.loads(output.getvalue())
        self.assertEqual(parser_error["error"]["code"], "invalid_arguments")

    def test_jsonl_events_are_isolated_and_raw_precedes_semantics(self):
        info = DeviceInfo("AA", "test", True)
        packet = parse_packet(b"\xaa\x02\x50\x00\x46\x00")
        unknown = parse_packet(b"\xaa\x34\x01")
        fake_device = Mock()

        def observe(**callbacks):
            callbacks["on_connection"]("connected", 0.0)
            callbacks["on_raw"](packet.raw, 0.1)
            callbacks["on_packet_timed"](packet, 0.1)
            callbacks["on_packet_timed"](unknown, 0.2)
            callbacks["on_remainder"](b"\xaa", 0.3)
            return Observation()

        fake_device.observe.side_effect = observe
        output = io.StringIO()
        with patch("src.ep10.cli._resolve_device", return_value=info), patch(
            "src.ep10.cli.EP10Device", return_value=fake_device
        ), redirect_stdout(output):
            result = main(["--jsonl", "--raw", "--debug", "watch", "--seconds", "1"])
        objects = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(result, 0)
        self.assertEqual([item["type"] for item in objects], ["connected", "raw", "battery", "unknown", "unknown"])
        self.assertEqual(objects[1]["data_hex"], packet.raw.hex())
        self.assertEqual(objects[1]["length"], len(packet.raw))
        self.assertEqual(objects[2]["left"], 80)
        self.assertTrue(objects[3]["complete"])
        self.assertFalse(objects[4]["complete"])

    def test_jsonl_lifecycle_has_reset_and_reconnect_events_without_sends(self):
        info = DeviceInfo("AA", "test", True)
        fake_device = Mock()

        def observe(**callbacks):
            callbacks["on_connection"]("connected", 0.0)
            callbacks["on_connection"]("closed", 0.2)
            callbacks["on_connection"]("reconnecting", 0.2)
            callbacks["on_connection"]("reconnected", 1.2)
            return Observation()

        fake_device.observe.side_effect = observe
        output = io.StringIO()
        with patch("src.ep10.cli._resolve_device", return_value=info), patch(
            "src.ep10.cli.EP10Device", return_value=fake_device
        ), redirect_stdout(output):
            result = main(["--jsonl", "--reconnect", "watch", "--seconds", "2"])
        objects = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(result, 0)
        self.assertEqual([item["type"] for item in objects], ["connected", "reset", "reconnecting", "reconnected"])
        self.assertEqual(objects[1]["reason"], "peer_closed")
        self.assertTrue(objects[1]["will_reconnect"])
        fake_device.observe.assert_called_once()
        self.assertNotIn("sendall", repr(fake_device.mock_calls))

    def test_status_without_observed_noise_state_stays_unknown(self):
        output = io.StringIO()
        with redirect_stdout(output):
            _status(DeviceInfo("AA", "test", False), Observation())
        self.assertIn("Noise Control: Unknown\n", output.getvalue())

    def test_status_displays_confirmed_transparency(self):
        observation = Observation(packets=[parse_packet(b"\xaa\x33\x02\xff")])
        output = io.StringIO()
        with redirect_stdout(output):
            _status(DeviceInfo("AA", "test", False), observation)
        self.assertIn("Noise Control: Transparency\n", output.getvalue())

    def _run_command_with_observation(self, command, observation):
        info = DeviceInfo("AA", "test", False)
        fake_device = Mock()
        fake_device.set_noise_control.return_value = observation
        output = io.StringIO()
        with patch("src.ep10.cli.device_info", return_value=info), patch(
            "src.ep10.cli.EP10Device", return_value=fake_device
        ), redirect_stdout(output):
            result = main(["--device", "AA", command])
        return result, output.getvalue()

    def test_normal_command_claim_is_not_confirmed_without_rx(self):
        result, output = self._run_command_with_observation("normal", Observation())
        self.assertEqual(result, 0)
        self.assertIn("Noise Control: Normal (commanded; RX confirmation reported separately)", output)
        self.assertNotIn("Noise Control observed:", output)

    def test_anc_command_and_confirmed_rx_are_distinct_statements(self):
        observation = Observation(packets=[parse_packet(b"\xaa\x33\x01\x68")])
        result, output = self._run_command_with_observation("anc", observation)
        self.assertEqual(result, 0)
        self.assertIn("Noise Control: ANC (commanded; RX confirmation reported separately)", output)
        self.assertIn("Noise Control observed: ANC", output)


class DeviceCaptureTests(unittest.TestCase):
    def _select_for(self, clock):
        def select(readers, _writers, _errors, timeout):
            sock = readers[0]
            if not sock.actions:
                clock.now += timeout
                return [], [], []
            clock.now += 0.1
            return [sock], [], []

        return select

    def test_raw_callback_precedes_framing_and_eof_is_nonfatal(self):
        clock = FakeClock()
        sock = FakeSocket([b"\xaa", b"\x02\x14\x00\x19\x00", b""])
        events = []
        packets = []
        with patch("src.ep10.device.open_rfcomm", return_value=sock), patch(
            "src.ep10.device.select.select", side_effect=self._select_for(clock)
        ):
            device = EP10Device(DeviceInfo("AA", "test", False), clock=clock)
            observation = device.observe(
                duration=5,
                on_raw=lambda data, elapsed: events.append(("raw", data, elapsed)),
                on_packet_timed=lambda packet, elapsed: events.append(("packet", packet.raw, elapsed)),
                on_connection=lambda event, elapsed: events.append((event, elapsed)),
                handle_disconnect=True,
            )

        self.assertEqual([event[0] for event in events], ["connected", "raw", "raw", "packet", "closed"])
        self.assertEqual(observation.packets[0].values, {"left": 20, "right": 25})
        self.assertEqual(observation.packet_timestamps, [0.2])
        self.assertAlmostEqual(events[-1][1], 0.3)
        self.assertTrue(sock.closed)

    def test_reconnect_is_passive_and_does_not_merge_pending_bytes(self):
        clock = FakeClock()
        first = FakeSocket([b"\xaa\x02\x14", ConnectionResetError()])
        second = FakeSocket([b"\x00\x19\x00"])
        open_attempts = 0
        events = []
        raw_events = []

        def open_socket(_address):
            nonlocal open_attempts
            open_attempts += 1
            if open_attempts == 2:
                try:
                    raise OSError(111, "connection refused")
                except OSError as exc:
                    raise BluetoothError("replacement RFCOMM failed") from exc
            return first if open_attempts == 1 else second

        with patch("src.ep10.device.open_rfcomm", side_effect=open_socket), patch(
            "src.ep10.device.select.select", side_effect=self._select_for(clock)
        ), patch("src.ep10.device.time.sleep", side_effect=lambda seconds: setattr(clock, "now", clock.now + seconds)):
            device = EP10Device(DeviceInfo("AA", "test", False), clock=clock)
            observation = device.observe(
                duration=2.5,
                on_raw=lambda data, elapsed: raw_events.append((data, elapsed)),
                on_remainder=lambda data, elapsed: events.append(("remainder", data, elapsed)),
                on_connection=lambda event, elapsed: events.append((event, elapsed)),
                reconnect=True,
                handle_disconnect=True,
            )

        self.assertEqual(observation.packets, [])
        self.assertEqual(observation.boundary_remainders, [(b"\xaa\x02\x14", 0.2)])
        self.assertEqual(raw_events[0][0], b"\xaa\x02\x14")
        self.assertAlmostEqual(raw_events[0][1], 0.1)
        self.assertEqual(raw_events[1][0], b"\x00\x19\x00")
        self.assertAlmostEqual(raw_events[1][1], 2.3)
        self.assertEqual(
            [event[0] for event in events],
            ["connected", "remainder", "closed", "reconnecting", "reconnected", "remainder"],
        )
        self.assertEqual(events[4][1], 2.2)
        self.assertEqual(events[-1][2], 2.5)
        self.assertEqual(observation.reconnections, 1)
        self.assertEqual(open_attempts, 3)
        self.assertEqual(first.sent, [])
        self.assertEqual(second.sent, [])
        self.assertAlmostEqual(clock.now, 2.5)

    def test_forever_reconnect_has_no_select_deadline_and_stays_internal(self):
        first = FakeSocket([ConnectionResetError()])
        second = FakeSocket([])
        open_attempts = 0
        select_timeouts = []
        events = []

        def open_socket(_address):
            nonlocal open_attempts
            open_attempts += 1
            return first if open_attempts == 1 else second

        def select_forever(readers, _writers, _errors, timeout):
            select_timeouts.append(timeout)
            if len(select_timeouts) == 1:
                return [readers[0]], [], []
            raise KeyboardInterrupt

        with patch("src.ep10.device.open_rfcomm", side_effect=open_socket), patch(
            "src.ep10.device.select.select", side_effect=select_forever
        ), patch("src.ep10.device.time.sleep") as sleep:
            device = EP10Device(DeviceInfo("AA", "test", False))
            with self.assertRaises(KeyboardInterrupt):
                device.observe(
                    duration=None,
                    on_connection=lambda event, elapsed: events.append(event),
                    reconnect=True,
                    handle_disconnect=True,
                )

        self.assertEqual(select_timeouts, [None, None])
        sleep.assert_called_once_with(1.0)
        self.assertEqual(open_attempts, 2)
        self.assertEqual(events, ["connected", "closed", "reconnecting", "reconnected"])
        self.assertTrue(first.closed)
        self.assertTrue(second.closed)


class SessionTests(unittest.TestCase):
    def _pipe(self, *requests):
        read_fd, write_fd = os.pipe()
        os.write(write_fd, ("\n".join(json.dumps(request) for request in requests) + "\n").encode())
        os.close(write_fd)
        return read_fd

    def test_startup_and_get_status_are_cached_without_socket_writes(self):
        sock = FakeSessionSocket([])
        output = []
        read_fd = self._pipe({"schema_version": 1, "request_id": "status-1", "command": "get_status"})
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [read_fd], [], []
            if calls == 2:
                return [], [sock], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", False),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: sock,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)

        self.assertEqual(sock.sent, [])
        result = next(item for item in output if item.get("type") == "result")
        self.assertTrue(result["ok"])
        self.assertEqual(result["observed"], {
            "battery": {"left": None, "right": None},
            "case_battery": None,
            "noise_control": None,
        })

    def test_invalid_session_requests_emit_errors_and_continue(self):
        sock = FakeSessionSocket([])
        output = []
        read_fd = self._pipe(
            {"schema_version": 2, "request_id": "bad", "command": "get_status"},
            {"schema_version": 1, "request_id": "good", "command": "get_status"},
        )
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [read_fd], [], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: sock,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)

        errors = [item for item in output if item.get("type") == "error"]
        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual(errors, [])
        self.assertEqual([item["request_id"] for item in results], ["bad", "good"])
        self.assertFalse(results[0]["ok"])
        self.assertEqual(results[0]["disposition"], "invalid")

    def test_nonblocking_connect_success_uses_write_readiness(self):
        pending = PendingSessionSocket()
        output = []
        read_fd, write_fd = os.pipe()
        calls = 0

        def selector(_readers, writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.assertEqual(writers, [])
                return [], [], []
            if calls == 2:
                self.assertEqual(writers, [pending])
                return [], [pending], []
            self.assertEqual(writers, [])
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", False),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: pending,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)
            os.close(write_fd)

        self.assertFalse(pending.blocking)
        self.assertTrue(pending.closed)
        self.assertEqual([item["type"] for item in output], ["connected"])

    def test_nonblocking_connect_failure_and_timeout_close_pending_socket(self):
        for socket_error, advance in ((errno.ECONNREFUSED, False), (0, True)):
            pending = PendingSessionSocket(socket_error=socket_error)
            output = []
            clock = SessionClock()
            read_fd, write_fd = os.pipe()
            calls = 0

            def selector(_readers, writers, _errors, _timeout):
                nonlocal calls
                calls += 1
                if calls == 1:
                    self.assertEqual(writers, [])
                    return [], [], []
                if calls == 2:
                    self.assertEqual(writers, [pending])
                    if advance:
                        clock.now = 5.0
                    return ([], [], []) if advance else ([], [pending], [])
                self.assertEqual(writers, [])
                raise KeyboardInterrupt

            try:
                session = EP10Session(
                    DeviceInfo("AA", "test", False),
                    duration=None,
                    stdin_fd=read_fd,
                    emit=output.append,
                    clock=clock,
                    opener=lambda _address: pending,
                    selector=selector,
                )
                with self.assertRaises(KeyboardInterrupt):
                    session.run()
            finally:
                os.close(read_fd)
                os.close(write_fd)

            self.assertTrue(pending.closed)
            self.assertIsNone(session.connecting_socket)
            self.assertEqual(output[-1]["type"], "error")
            self.assertEqual(output[-1]["error"]["code"], "connection_failed")

    def test_connecting_request_fails_immediately_and_is_not_sent_after_connect(self):
        pending = PendingSessionSocket()
        output = []
        read_fd = self._pipe({"schema_version": 1, "request_id": "early", "command": "set_noise_control", "noise_control": "anc"})
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [read_fd], [], []
            if calls == 2:
                return [], [pending], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", False),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: pending,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)

        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["ok"])
        self.assertEqual(results[0]["disposition"], "disconnected")
        self.assertEqual(pending.sent, [])

    def test_prefilled_stdin_is_drained_before_immediate_initial_connect(self):
        sock = FakeSessionSocket([])
        output = []
        read_fd = self._pipe({"schema_version": 1, "request_id": "early", "command": "set_noise_control", "noise_control": "anc"})
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [read_fd], [], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", False),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: sock,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)

        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["disposition"], "disconnected")
        self.assertEqual(sock.sent, [])

    def test_two_prefilled_chunks_are_drained_before_immediate_initial_connect(self):
        sock = FakeSessionSocket([])
        output = []
        read_fd, write_fd = os.pipe()
        first_chunk = b'{"schema_version":1,"request_id":"early","command":"set_noise_control","noise_control":"'
        second_chunk = b'anc"}\n'
        calls = 0
        opened = []

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls in {1, 2}:
                return [read_fd], [], []
            if calls == 3:
                return [], [], []
            raise KeyboardInterrupt

        def opener(_address):
            opened.append(True)
            return sock

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", False),
                stdin_fd=read_fd,
                emit=output.append,
                opener=opener,
                selector=selector,
            )
            with patch("src.ep10.session.os.read", side_effect=[first_chunk, second_chunk]):
                with self.assertRaises(KeyboardInterrupt):
                    session.run()
        finally:
            os.close(read_fd)
            os.close(write_fd)

        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["disposition"], "disconnected")
        self.assertEqual(opened, [True])
        self.assertEqual(sock.sent, [])

    def test_simultaneous_stdin_and_connect_readiness_drains_stdin_first(self):
        pending = PendingSessionSocket()
        output = []
        read_fd, write_fd = os.pipe()
        calls = 0
        request = b'{"schema_version":1,"request_id":"simultaneous","command":"set_noise_control","noise_control":"anc"}\n'

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            if calls == 2:
                os.write(write_fd, request)
                os.close(write_fd)
                return [read_fd], [pending], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", False),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: pending,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)

        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["disposition"], "disconnected")
        self.assertEqual(pending.sent, [])

    def test_backoff_request_fails_and_is_not_sent_after_retry(self):
        failed = PendingSessionSocket(socket_error=errno.ECONNREFUSED)
        replacement = FakeSessionSocket([])
        output = []
        clock = SessionClock()
        read_fd, write_fd = os.pipe()
        calls = 0

        def opener(_address):
            return failed if not failed.closed else replacement

        def selector(_readers, writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.assertEqual(writers, [])
                return [], [], []
            if calls == 2:
                self.assertEqual(writers, [failed])
                return [], [failed], []
            if calls == 3:
                os.write(write_fd, b'{"schema_version":1,"request_id":"backoff","command":"set_noise_control","noise_control":"anc"}\n')
                os.close(write_fd)
                clock.now = 1.0
                return [], [], []
            if calls == 4:
                return [read_fd], [], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", False),
                duration=None,
                reconnect=True,
                stdin_fd=read_fd,
                emit=output.append,
                clock=clock,
                opener=opener,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)
            try:
                os.close(write_fd)
            except OSError:
                pass

        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["ok"])
        self.assertEqual(replacement.sent, [])

    def test_eof_closes_connected_socket(self):
        sock = FakeSessionSocket([])
        output = []
        read_fd, write_fd = os.pipe()
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            if calls == 2:
                os.close(write_fd)
                return [read_fd], [], []
            raise AssertionError("EOF should end the session")

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: sock,
                selector=selector,
            )
            self.assertEqual(session.run(), 0)
        finally:
            os.close(read_fd)
            try:
                os.close(write_fd)
            except OSError:
                pass

        self.assertTrue(sock.closed)

    def test_broken_output_closes_socket(self):
        sock = FakeSessionSocket([])
        read_fd, write_fd = os.pipe()

        def broken_output(_payload):
            raise BrokenPipeError

        calls = 0

        def selector(*_args):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                stdin_fd=read_fd,
                emit=broken_output,
                opener=lambda _address: sock,
                selector=selector,
            )
            with self.assertRaises(SessionOutputClosed):
                session.run()
        finally:
            os.close(read_fd)
            os.close(write_fd)

        self.assertTrue(sock.closed)

    def test_fragmented_and_oversized_input_remain_framed(self):
        sock = FakeSessionSocket([])
        output = []
        session = EP10Session(DeviceInfo("AA", "test", True), emit=output.append)
        session.socket = sock
        session.connection_generation = 1
        request = b'{"schema_version":1,"request_id":"status","command":"get_status"}\n'
        session._consume_stdin(request[:17])
        self.assertEqual([item for item in output if item.get("type") == "result"], [])
        session._consume_stdin(request[17:])
        session._consume_stdin(b"x" * (64 * 1024 + 1))
        session._consume_stdin(b"\n")
        results = [item for item in output if item.get("type") == "result"]
        errors = [item for item in output if item.get("type") == "error"]
        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["error"]["code"], "invalid_arguments")
        self.assertEqual(sock.sent, [])

    def test_generation_reset_clears_cache_and_framing(self):
        sock = FakeSessionSocket([])
        output = []
        session = EP10Session(DeviceInfo("AA", "test", True), emit=output.append, opener=lambda _address: sock)
        session.socket = sock
        session.connection_generation = 4
        session.cache.left = 90
        session.cache.noise_control = "anc"
        session._framing = b"partial"
        session._reset_connection()
        self.assertTrue(sock.closed)
        self.assertEqual(session.cache.left, None)
        self.assertEqual(session.cache.noise_control, None)
        self.assertEqual(session._framing, b"")

    def test_epipe_reset_is_recoverable_and_does_not_replay_output(self):
        first = ScriptedSendSessionSocket([2, OSError(errno.EPIPE, "broken pipe")])
        second = FakeSessionSocket([])
        output = []
        clock = SessionClock()
        read_fd, write_fd = os.pipe()
        request_data = b'{"schema_version":1,"request_id":"first","command":"set_noise_control","noise_control":"anc"}\n'
        calls = 0

        def opener(_address):
            return first if not first.closed else second

        def selector(readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            if calls == 2:
                os.write(write_fd, request_data)
                os.close(write_fd)
                return [read_fd], [], []
            if calls == 3:
                return [], [first], []
            if calls == 4:
                clock.now = 1.0
                return [], [], []
            if calls == 5:
                return [], [], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                duration=None,
                reconnect=True,
                stdin_fd=read_fd,
                emit=output.append,
                clock=clock,
                opener=opener,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)
            try:
                os.close(write_fd)
            except OSError:
                pass

        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["disposition"], "delivery_unknown")
        self.assertEqual(second.sent, [])
        self.assertTrue(first.closed)
        self.assertTrue(second.closed)

    def test_three_mode_requests_are_fifo_serialized_on_one_live_socket(self):
        sock = FakeSessionSocket([])
        output = []
        read_fd, write_fd = os.pipe()
        requests = (
            {"schema_version": 1, "request_id": "one", "command": "set_noise_control", "noise_control": "normal"},
            {"schema_version": 1, "request_id": "two", "command": "set_noise_control", "noise_control": "anc"},
            {"schema_version": 1, "request_id": "three", "command": "set_noise_control", "noise_control": "transparency"},
        )
        request_data = ("\n".join(json.dumps(request) for request in requests) + "\n").encode()
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            if calls == 2:
                os.write(write_fd, request_data)
                os.close(write_fd)
                return [read_fd], [], []
            if calls == 3:
                return [], [sock], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: sock,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)
            try:
                os.close(write_fd)
            except OSError:
                pass

        self.assertEqual(len(sock.sent), 3)
        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual([item["request_id"] for item in results], ["one", "two", "three"])
        self.assertTrue(all(item["ok"] and item["disposition"] == "sent" for item in results))
        self.assertFalse(any(item.get("type") == "noise_control" for item in output))
        self.assertGreaterEqual(calls, 2)

    def test_partial_nonblocking_writes_preserve_exact_fifo_bytes(self):
        sock = ScriptedSendSessionSocket([2, 1, 3, 1, 2, 4, 1, 1, 2])
        output = []
        read_fd, write_fd = os.pipe()
        requests = (
            {"schema_version": 1, "request_id": "one", "command": "set_noise_control", "noise_control": "normal"},
            {"schema_version": 1, "request_id": "two", "command": "set_noise_control", "noise_control": "anc"},
            {"schema_version": 1, "request_id": "three", "command": "set_noise_control", "noise_control": "transparency"},
        )
        request_data = ("\n".join(json.dumps(request) for request in requests) + "\n").encode()
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            if calls == 2:
                os.write(write_fd, request_data)
                os.close(write_fd)
                return [read_fd], [], []
            if calls == 3:
                return [], [sock], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: sock,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)
            try:
                os.close(write_fd)
            except OSError:
                pass

        self.assertEqual(b"".join(sock.sent), COMMANDS["normal"] + COMMANDS["anc"] + COMMANDS["transparency"])
        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual([item["request_id"] for item in results], ["one", "two", "three"])

    def test_partial_write_failure_is_delivery_unknown_and_not_replayed(self):
        sock = ScriptedSendSessionSocket([2, OSError(errno.EPIPE, "broken pipe")])
        output = []
        read_fd, write_fd = os.pipe()
        request_data = b'{"schema_version":1,"request_id":"partial","command":"set_noise_control","noise_control":"anc"}\n'
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            if calls == 2:
                os.write(write_fd, request_data)
                os.close(write_fd)
                return [read_fd], [], []
            if calls == 3:
                return [], [sock], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: sock,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)
            try:
                os.close(write_fd)
            except OSError:
                pass

        result = next(item for item in output if item.get("type") == "result")
        self.assertFalse(result["ok"])
        self.assertEqual(result["disposition"], "delivery_unknown")
        self.assertEqual(b"".join(sock.sent), COMMANDS["anc"][:2])

    def test_queued_not_yet_written_requests_fail_together_on_reset(self):
        sock = ScriptedSendSessionSocket([BlockingIOError(errno.EAGAIN, "would block")])
        sock.actions = [b""]
        output = []
        read_fd, write_fd = os.pipe()
        request_data = b'{"schema_version":1,"request_id":"one","command":"set_noise_control","noise_control":"normal"}\n{"schema_version":1,"request_id":"two","command":"set_noise_control","noise_control":"anc"}\n'
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            if calls == 2:
                os.write(write_fd, request_data)
                os.close(write_fd)
                return [read_fd], [], []
            if calls == 3:
                return [], [sock], []
            if calls == 4:
                return [sock], [], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                stdin_fd=read_fd,
                emit=output.append,
                opener=lambda _address: sock,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)
            try:
                os.close(write_fd)
            except OSError:
                pass

        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual([item["request_id"] for item in results], ["one", "two"])
        self.assertTrue(all(item["disposition"] == "connection_lost_not_sent" for item in results))

    def test_reset_closes_old_socket_before_reconnect_without_replaying_request(self):
        first = FakeSessionSocket([ConnectionResetError()])
        second = FakeSessionSocket([])
        output = []
        clock = SessionClock()
        read_fd, write_fd = os.pipe()
        request_data = b'{"schema_version":1,"request_id":"anc-1","command":"set_noise_control","noise_control":"anc"}\n'
        calls = 0

        def opener(_address):
            if first.closed:
                self.assertEqual(second.sent, [])
                return second
            return first

        def selector(readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], [], []
            if calls == 2:
                os.write(write_fd, request_data)
                os.close(write_fd)
                return [read_fd], [], []
            if calls == 3:
                return [], [first], []
            if calls == 4:
                self.assertIs(readers[0], first)
                return [first], [], []
            if calls == 5:
                clock.now = 1.0
                return [], [], []
            if calls == 6:
                return [], [], []
            raise KeyboardInterrupt

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", True),
                duration=None,
                reconnect=True,
                stdin_fd=read_fd,
                emit=output.append,
                clock=clock,
                opener=opener,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)
            try:
                os.close(write_fd)
            except OSError:
                pass

        self.assertTrue(first.closed)
        self.assertTrue(second.closed)
        self.assertEqual(len(first.sent), 1)
        self.assertEqual(second.sent, [])
        self.assertEqual([item["type"] for item in output if item["type"] in {"reset", "reconnecting", "reconnected"}], ["reset", "reconnecting", "reconnected"])

    def test_disconnected_command_fails_once_and_is_not_replayed(self):
        output = []
        read_fd = self._pipe({"schema_version": 1, "request_id": "lost", "command": "set_noise_control", "noise_control": "anc"})
        calls = 0

        def selector(_readers, _writers, _errors, _timeout):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [read_fd], [], []
            raise KeyboardInterrupt

        def opener(_address):
            raise OSError("offline")

        try:
            session = EP10Session(
                DeviceInfo("AA", "test", False),
                stdin_fd=read_fd,
                emit=output.append,
                opener=opener,
                selector=selector,
            )
            with self.assertRaises(KeyboardInterrupt):
                session.run()
        finally:
            os.close(read_fd)

        results = [item for item in output if item.get("type") == "result"]
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["ok"])
        self.assertEqual(results[0]["disposition"], "disconnected")


if __name__ == "__main__":
    unittest.main()
