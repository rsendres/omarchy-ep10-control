# ep10ctl

Small, dependency-free controller for Baseus Bass EP10 Pro on Linux/BlueZ.
It opens an RFCOMM socket directly from Python; it never creates or uses
`/dev/rfcomm0` and needs no `sudo`.

## Omarchy plugin

The optional Omarchy plugin adds a subdued right-side panel glyph with the
minimum known left/right battery level. Click the glyph to open a popup with
noise-control actions for Normal, ANC, and Transparency.

Prerequisites:

- Omarchy with Quickshell and its native plugin commands;
- BlueZ and the `busctl` command available;
- the EP10 Pro paired and known to BlueZ; and
- `python3` available.

From a checkout, preview the non-mutating installation first, then install:

```bash
git clone https://github.com/rsendres/omarchy-ep10-control.git
cd omarchy-ep10-control
./scripts/install --dry-run
./scripts/install
```

The installer copies and validates the owned plugin payload, reloads native
plugin discovery, and enables `dev.ricardo.ep10-control` without overriding
the manifest's right-side default. Verify discovery and enabled state with:

```bash
omarchy plugin list --json
omarchy plugin list --json | jq '.[] | select(.id == "dev.ricardo.ep10-control")'
```

When enabled, the plugin appears in the right section of the Omarchy panel;
click its glyph to open the noise-control popup. Re-running `./scripts/install`
with an unchanged payload is a no-op. An update replaces only the owned
payload and preserves the plugin's enabled/disabled state and existing bar
placement. Remove it with:

```bash
./scripts/uninstall
```

If installation refuses a duplicate ID, unsafe destination, symlink, extra
file, or modified owned payload, do not delete arbitrary plugin directories.
Keep the canonical checkout and follow the ownership, validation, recovery,
and quarantine guidance in [`docs/PLUGIN.md`](docs/PLUGIN.md).

## Usage

```bash
./ep10ctl status
./ep10ctl anc
./ep10ctl transparency
./ep10ctl normal
./ep10ctl --device 82:D6:10:52:A0:84 --debug anc
./ep10ctl watch
./ep10ctl watch --seconds 30
./ep10ctl watch --forever
./ep10ctl watch --raw --reconnect
./ep10ctl session --jsonl --reconnect --forever
```

Without `--device`, discovery queries BlueZ's system D-Bus through the native
`busctl` command and matches the Device1 Name or Alias `Baseus Bass EP10 Pro`.
`--debug` prints timestamped TX and received RX chunks in hexadecimal to
standard error. `--raw` is available for `watch` and prints each socket receive
chunk before framing. `--reconnect` applies to both `watch` and `session`: it
passively reopens the socket after a device closure and retries transient
replacement transport failures about once per second. `--seconds` is the total watch time,
including all reconnect waits. `--forever` is mutually exclusive with
`--seconds`, runs until interrupted, and is valid for `watch` and the frontend
`session` command. Unlike the default, it passes no capture deadline to the
device loop.

There are two separate recovery levels. At the device level,
`watch --reconnect` handles recoverable RFCOMM resets internally and keeps the
same passive watch alive without resending a command. At the process level, the
Quickshell backend supervises its forever-mode watcher and uses bounded
backoff only if that watcher process actually exits. The backend therefore has
no regular 30-second watcher restart.

The only transmitted packets are the experimentally confirmed commands:

| Mode | Bytes |
| --- | --- |
| Normal | `ba 34 00 ff` |
| ANC | `ba 34 01 68` |
| Transparency | `ba 34 02 ff` |

`status` sends no protocol command; it listens briefly for packets that the
earbuds send spontaneously. It parses only confirmed fields: `aa 02` left/right
battery, `aa 27` case battery, `aa 33 01 68` ANC, and `aa 33 02 ff`
Transparency. The possible Normal/off response `aa 33 00 ff` remains
unconfirmed and is reported as `Unknown`; everything else is also unknown.

Noise-mode commands report the requested state separately as commanded, for
example `Noise Control: Normal (commanded; RX confirmation reported separately)`. This is not
evidence that the earbuds changed state. If the five-second capture contains a
confirmed ANC or Transparency frame, the CLI additionally prints
`Noise Control observed: ANC` or `Noise Control observed: Transparency`.
Without such RX evidence, the observed state is not inferred or persisted.

`watch` is a passive capture mode: it sends no bytes and prints every complete
response frame as it arrives, together with a conservative parse. Frames whose
meaning or layout is not established are printed as `Unknown`.
It listens for 30 seconds by default; `--seconds` changes that duration. Any
incomplete bytes remaining when capture ends are also printed as `Unknown`.
After a noise-mode command, the CLI retains the RFCOMM connection for five
seconds. With `--debug`, every complete or unknown frame received during that
window is printed as `[{elapsed:.3f}] RX: <hex>` followed by `Parsed: ...`; an incomplete
terminal remainder is printed as `Parsed: Unknown`. Capture RX/TX lines use a
single elapsed timestamp in milliseconds, starting at the beginning of capture.

Observed capture notes remain deliberately conservative: `aa 34 01` is a
candidate ACK but is `Unknown`; `aa 30 01` is an independent `Unknown` frame;
and observed `aa 80 ...` frames are also `Unknown`. No state mappings have been
added for these observations, and Normal/off remains unconfirmed.

## Structured API v1

`--json` is available for the one-shot `status`, `normal`, `anc`, and
`transparency` commands and emits exactly one JSON object. `--jsonl` is
available for `watch` and `session` and emits flushed JSON objects per line.
`--forever` may not be combined with `--seconds`. These output
modes are mutually exclusive and incompatible uses, invalid arguments, and
parser failures emit an `invalid_arguments` error with exit status 2. Human
output is unchanged without either flag. Debug diagnostics remain on stderr.

Every object has `schema_version: 1`. Device identity is
`{"address": string, "name": string|null, "connected": boolean|null}`.
Machine noise values are lowercase (`normal`, `anc`, `transparency`), and
unknown values are JSON `null`.

One-shot `status` has this shape:

```json
{"schema_version":1,"type":"status","device":{"address":"AA","name":null,"connected":null},"observed":{"battery":{"left":null,"right":null},"case_battery":null,"noise_control":null}}
```

One-shot mode commands have this shape; `observed.noise_control` is independent
RX evidence and can remain null even after a successful command:

```json
{"schema_version":1,"type":"mode","device":{"address":"AA","name":null,"connected":null},"commanded":{"noise_control":"normal"},"observed":{"noise_control":null}}
```

`watch --jsonl` starts with `connected` (`elapsed_seconds: number`, `device`),
then emits known `battery` (`left: int`, `right: int`), `case_battery`
(`case: int`), and `noise_control` (`noise_control: string`) events. Every
event has rounded `elapsed_seconds`. With `--raw`, each `raw` event
(`data_hex: string`, lowercase contiguous hex; `length: int`) precedes any
semantic events derived from that receive chunk. With `--debug`, unknown
complete frames and incomplete terminal data are emitted as `unknown`
(`data_hex: string`, `complete: true|false`); otherwise they are omitted. A
peer closure emits `reset` (`reason: "peer_closed"`, `will_reconnect: boolean`);
reconnecting watch emits exactly one `reconnecting` followed by `reconnected`
when successful. Watch remains passive and sends no bytes.

Structured errors use `{schema_version: 1, type: "error", error: {code,
message}}`; JSONL errors also include `elapsed_seconds` when known. Stable
codes are `bluez_unavailable`, `device_not_found`, `connection_failed`,
`io_failed`, `internal_error`, `interrupted`, and `invalid_arguments`. Runtime
errors exit 1 and interruption exits 130; a completed watch or one-shot with
null observations exits 0. There is not yet an external JSON Schema document.

## Persistent frontend session

`session` is a strict frontend-only transport: it requires `--jsonl` and
rejects `--json`. The intended invocation is:

```bash
ep10ctl session --jsonl --reconnect --forever
```

It owns one RFCOMM connection and multiplexes passive observation with
newline-delimited JSON requests on stdin. A request requires
`schema_version: 1` and a nonempty `request_id`, then is either:

```json
{"schema_version":1,"request_id":"s-1","command":"get_status"}
{"schema_version":1,"request_id":"s-2","command":"set_noise_control","noise_control":"anc"}
```

`get_status` reports only the current-generation cache and never opens a
connection or sends a byte. A connected mode request emits one correlated
`result` with `ok:true`, `disposition:"sent"`, the current
`connection_generation`, and `commanded.noise_control`; this means local socket
acceptance, not observed device state. Only a later confirmed RX event can
change `noise_control`.

Session recovery has two levels: `--reconnect` passively retries a recoverable
RFCOMM reset inside the same session process, while a process supervisor may
restart the session only if that process exits. Requests are serialized in
stdin FIFO order on the current connection. A reset closes the old socket,
clears its generation cache, and never replays a request or command byte onto a
replacement connection; disconnected requests fail immediately and are not
retained.
