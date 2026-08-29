# Quickshell device backend

This directory is an isolated, nonvisual integration for `ep10ctl`.  The
reusable `DeviceBackend.qml` owns exactly one asynchronous
`Quickshell.Io.Process`. It runs the persistent JSONL session
`ep10ctl session --jsonl --reconnect --forever`, which is the sole RFCOMM owner
for status, commands, and observations. All structured input is read
line-by-line with `SplitParser` and decoded as JSON; Bluetooth framing and
protocol bytes remain entirely inside `ep10ctl`.

`DeviceBackend` exposes connection, battery, commanded/observed mode, pending,
staleness, error, and timestamp properties.  `lastUpdated` is Unix seconds.
The `connected` property maps an unknown or JSON `null` connection value to
`false`.  `executablePath` is empty by default, which resolves `ep10ctl` via
`PATH`; set it to an absolute executable path for local development.  The
developer probe has an editable `developerExecutablePath` placeholder.

## Isolated probe

From the repository root, with `qs` available:

```bash
qs -p quickshell/dev/BackendProbe.qml
```

`BackendProbe.qml` only instantiates the backend and logs property changes.  It
does not register an Omarchy panel or popup.  Its executable path is
source-configured: set `developerExecutablePath` to this repository's absolute
`ep10ctl` path, then run the command above.  Alternatively, from the repository
root, the PATH route is:

```bash
PATH="$PWD:$PATH" qs -p quickshell/dev/BackendProbe.qml
```

The source-configured form looks like this:

```qml
property string developerExecutablePath: "/absolute/path/to/omarchy-ep10-control/ep10ctl"
```

## Development test window

From the repository root, run the compact live UI with:

```bash
PATH="$PWD:$PATH" qs -p quickshell/dev/BackendTestWindow.qml
```

## Visual demo

From the repository root, run the isolated popup with:

```bash
PATH="$PWD:$PATH" qs -p quickshell/ui/Ep10Demo.qml
```

The backend enables `Process.stdinEnabled` and writes requests only after the
session process emits `started`, using `Process.write(JSON.stringify(request) +
"\n")`. Status requests use correlated `get_status` records; mode requests
use correlated `set_noise_control` records. Requests are not queued or replayed
when the child exits, and successful command delivery is not treated as RX
evidence. Only a later `noise_control` session event updates `observedMode`.

## Offline mock verification

The developer-only mock implements the same persistent session invocation used
by the backend and emits no device/protocol data. Run this deterministic probe
from the repository root:

```bash
timeout 4s qs -p quickshell/dev/MockBackendProbe.qml
```

The timeout is expected (the probe stays alive while the mock session stream is
open), so an exit status of `124` is normal.  The output should include these
transitions, in this order (along with battery/staleness logs):

```text
mock probe: calling setAnc
mock commandedMode: anc
mock pending: true
mock pending: false
mock observedMode: anc
```

The `setAnc` call first produces `commandedMode: anc` and `pending: true`; its
correlated `sent` result clears that request and pending state. The mode result
has no observed value. `observedMode: anc` comes only from the delayed
`noise_control` session event.

## Crash/restart verification

The nonvisual crash probe uses a dedicated offline session executable. It sends
two rapid mode requests, exits the first child before either result, and lets
the backend restart it through its one-second process-level backoff:

```bash
timeout 4s qs -p quickshell/dev/CrashBackendProbe.qml
```

Exit status `124` is expected. The output must include the following observations:

```text
crash probe: issuing rapid setAnc/setTransparency
crash probe error: session process exited unexpectedly (...); canceled 2 outstanding request(s)
crash probe outstanding: {}
crash probe pending: false
crash probe: session started #2
crash probe verified: outstanding cleared, pending false, error visible, no replay
```

The restarted child reports an explicit `replayed_request` error if either old
command is written again. The backend preserves that stable error code, and the
probe treats the sentinel as failure even if it arrives after the initial
verification timer; its absence verifies that child exit clears the outstanding
map and does not replay commands.

## Limitations

There are two recovery levels. The session process uses `--reconnect` to handle
recoverable RFCOMM resets internally and remains passive, without replaying
requests. The Quickshell backend uses bounded exponential backoff (1–30
seconds) only when the entire session process exits; it never launches a
separate status, watch, or mode process and never issues a recovery command.
Real connected hardware and a working BlueZ environment are required for
meaningful observations. The backend intentionally does not infer an observed
noise mode from a successful command, and it does not retry or queue mode
commands across child exits.
