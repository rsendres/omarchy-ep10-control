# Omarchy plugin install contract

This repository is the plugin root for `dev.ricardo.ep10-control`. Installation
uses an owned, validator-safe copy; it does not use a top-level plugin
symlink. The destination is exactly:

```text
$HOME/.config/omarchy/plugins/dev.ricardo.ep10-control
```

`HOME` must be nonempty and absolute. `XDG_CONFIG_HOME` is intentionally not
used.

## Owned payload

The installer copies exactly these repository files into the destination:

```text
manifest.json                         0644
ep10ctl                               0755
quickshell/DeviceBackend.qml          0644
quickshell/plugin/Service.qml        0644
quickshell/plugin/BarWidget.qml      0644
quickshell/ui/Ep10Popup.qml           0644
src/ep10/__init__.py                  0644
src/ep10/bluetooth.py                 0644
src/ep10/cli.py                       0644
src/ep10/device.py                    0644
src/ep10/protocol.py                  0644
src/ep10/session.py                   0644
```

The installed tree also contains the generated ownership marker
`.ep10ctl-owned` and payload checksum `.ep10ctl.sha256`, both mode `0644`.
No demos, probes, tests, docs, scripts, `.git`, `__pycache__`, symlinks, or
special files are installed. The installer stages the copy on the same
filesystem, validates the real stage with the native validator, and publishes
it with an atomic rename.

`Service.qml` resolves `../../ep10ctl` with `Qt.resolvedUrl()` relative to its
own plugin file and converts the resulting `file://` URL to a local absolute
path. It therefore runs the copied plugin-relative executable, not `PATH` or a
hardcoded home path.

## Future installation

Installation is intentionally **not performed by this phase**. After the
planned bar-widget entry point is present and explicit authorization is given,
run from the repository root:

```bash
./scripts/install
```

Before mutation, the script validates the source, checks the native catalog for
ID ownership, and refuses another manifest/source using the stable ID. It then
copies and validates the owned payload at the exact destination above. On a
fresh install it requests a native shell rescan, polls `omarchy plugin list
--json` up to 40 times at 0.05-second intervals, and enables without placement:

```bash
omarchy-shell shell rescanPlugins
omarchy plugin list --json
omarchy plugin enable dev.ricardo.ep10-control
```

Native enable updates only the user's `$HOME/.config/omarchy/shell.json` by
adding one bar entry; the manifest's `defaultSection` selects the right
section. No system file is changed. The contract does not make claims about
other shell configuration arrays beyond this verified bar-entry effect.

An unchanged owned payload is an actual no-op: it performs no rescan, enable,
disable, or shell configuration change. An upgrade uses an atomic replacement,
preserves the existing enabled/disabled state and bar placement, and never
disables or repositions the plugin. The scripts do not promise rollback of
native shell configuration if a native operation fails; filesystem rollback is
conservative and restores the prior payload where possible.

## Dry-run and removal

Safe, non-mutating previews are:

```bash
./scripts/install --dry-run
./scripts/uninstall --dry-run
```

Dry-run validation and catalog/list reads are allowed, but no paths are
created, no staging or quarantine is made, and no rescan, enable, disable, or
configuration mutation is performed.

After an installed destination is confirmed to be an unmodified exact owned
tree, future removal is:

```bash
./scripts/uninstall
```

Uninstall never uses native `omarchy plugin remove` because that command makes
a backup. If the plugin is enabled, it first calls native disable while the
directory is discoverable, then atomically quarantines the owned directory and
requests a shell rescan. Only after that does it delete the validated,
allowlisted files and known empty directories. If disable, rescan, validation,
or deletion fails, the payload or quarantine is left safely in place. An
absent destination is idempotent. Repository files and other plugins are never
deleted.

No mutating install, uninstall, enable, disable, rescan, or shell
configuration operation is executed as part of this implementation phase.
