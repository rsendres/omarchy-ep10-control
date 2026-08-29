# ep10ctl

Small, dependency-free controller for Baseus Bass EP10 Pro on Linux/BlueZ.
It opens an RFCOMM socket directly from Python; it never creates or uses
`/dev/rfcomm0` and needs no `sudo`.

## Usage

```bash
./ep10ctl status
./ep10ctl anc
./ep10ctl transparency
./ep10ctl normal
./ep10ctl --device 82:D6:10:52:A0:84 --debug anc
./ep10ctl watch
./ep10ctl watch --seconds 30
```

Without `--device`, discovery queries BlueZ's system D-Bus through the native
`busctl` command and matches the Device1 Name or Alias `Baseus Bass EP10 Pro`.
`--debug` prints TX and RX bytes in hexadecimal to standard error.

The only transmitted packets are the experimentally confirmed commands:

| Mode | Bytes |
| --- | --- |
| Normal | `ba 34 00 ff` |
| ANC | `ba 34 01 68` |
| Transparency | `ba 34 02 ff` |

`status` sends no protocol command; it listens briefly for packets that the
earbuds send spontaneously. It parses only confirmed fields: `aa 02` left/right
battery, `aa 27` case battery, and the observed `aa 33 01 68` ANC state.
Everything else is reported as unknown.

`watch` is a passive capture mode: it sends no bytes and prints every complete
known-layout response frame as it arrives, together with a conservative parse.
Frames whose meaning or layout is not established are printed as `Unknown`.
After a noise-mode command, the CLI now retains the RFCOMM connection for five
seconds; use `--debug` to see every received byte sequence during that window.
