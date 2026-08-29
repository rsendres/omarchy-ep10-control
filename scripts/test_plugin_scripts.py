#!/usr/bin/env python3
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ID = "dev.ricardo.ep10-control"
PAYLOAD_FILES = (
    "manifest.json",
    "ep10ctl",
    "quickshell/DeviceBackend.qml",
    "quickshell/plugin/Service.qml",
    "quickshell/plugin/BarWidget.qml",
    "quickshell/ui/Ep10Popup.qml",
    "src/ep10/__init__.py",
    "src/ep10/bluetooth.py",
    "src/ep10/cli.py",
    "src/ep10/device.py",
    "src/ep10/protocol.py",
    "src/ep10/session.py",
)
PAYLOAD_DIRS = ("quickshell", "quickshell/plugin", "quickshell/ui", "src", "src/ep10")


MOCK_NATIVE = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import subprocess
import sys

PLUGIN_ID = "dev.ricardo.ep10-control"
state_path = Path(os.environ["MOCK_STATE"])
log_path = Path(os.environ["MOCK_LOG"])
destination = Path(os.environ["MOCK_DEST"])
catalog_path = Path(os.environ["MOCK_CATALOG"])

def state():
    if not state_path.exists():
        return []
    return json.loads(state_path.read_text())

def save(value):
    state_path.write_text(json.dumps(value))

def log(value):
    with log_path.open("a") as stream:
        stream.write(value + "\n")

name = Path(sys.argv[0]).name
args = sys.argv[1:]
if name == "omarchy-plugin-catalog":
    sys.stdout.write(catalog_path.read_text())
    raise SystemExit(0)
if name == "omarchy-shell":
    if args == ["shell", "rescanPlugins"]:
        log("rescan")
        if os.environ.get("MOCK_RESCAN_FAIL") == "1":
            raise SystemExit(1)
        entries = [item for item in state() if item.get("id") != PLUGIN_ID]
        if destination.is_dir() and not destination.is_symlink():
            previous = next((item for item in state() if item.get("id") == PLUGIN_ID), {})
            enabled = previous.get("enabled", False)
            if os.environ.get("MOCK_FORCE_ENABLED_ON_RESCAN") == "1":
                enabled = True
            if os.environ.get("MOCK_FORCE_DISABLED_ON_RESCAN") == "1":
                enabled = False
            entries.append({"id": PLUGIN_ID, "enabled": enabled})
        save(entries)
        raise SystemExit(0)
    raise SystemExit(2)
if name == "omarchy":
    if args[:2] == ["plugin", "validate"] and len(args) == 3:
        log("validate " + args[2])
        raise SystemExit(subprocess.call(["/usr/share/omarchy/bin/omarchy-plugin-validate", args[2]]))
    if args == ["plugin", "list", "--json"]:
        sys.stdout.write(json.dumps(state()))
        raise SystemExit(0)
    if args[:2] in (["plugin", "enable"], ["plugin", "disable"]) and len(args) == 3:
        action = args[1]
        log(action + " " + " ".join(args[2:]))
        entries = state()
        for item in entries:
            if item.get("id") == args[2]:
                item["enabled"] = action == "enable"
        save(entries)
        raise SystemExit(0)
raise SystemExit(2)
'''


class PluginScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.repo = self.base / "repo"
        self.home = self.base / "home"
        self.bin = self.base / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for rel in ("scripts/install", "scripts/uninstall"):
            target = self.repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, target)
            target.chmod(0o755)
        for rel in PAYLOAD_FILES:
            if rel == "quickshell/plugin/BarWidget.qml":
                continue
            target = self.repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, target)
        bar = self.repo / "quickshell/plugin/BarWidget.qml"
        bar.parent.mkdir(parents=True, exist_ok=True)
        bar.write_text("import QtQuick\nItem {}\n")

        self.destination = self.home / ".config/omarchy/plugins" / PLUGIN_ID
        self.state_path = self.base / "state.json"
        self.catalog_path = self.base / "catalog.json"
        self.log_path = self.base / "native.log"
        self.state_path.write_text("[]")
        self.catalog_path.write_text("[]")
        self.log_path.write_text("")
        mock = self.bin / "mock-native"
        mock.write_text(MOCK_NATIVE)
        mock.chmod(0o755)
        for name in ("omarchy", "omarchy-plugin-catalog", "omarchy-shell"):
            shutil.copy2(mock, self.bin / name)
            (self.bin / name).chmod(0o755)
        self.env = os.environ.copy()
        self.env.update({
            "HOME": str(self.home),
            "PATH": str(self.bin) + os.pathsep + self.env.get("PATH", ""),
            "MOCK_STATE": str(self.state_path),
            "MOCK_CATALOG": str(self.catalog_path),
            "MOCK_LOG": str(self.log_path),
            "MOCK_DEST": str(self.destination),
            "OMARCHY_PATH": "/usr/share/omarchy",
        })

    def tearDown(self):
        self.temp.cleanup()

    def run_script(self, name, *args):
        return subprocess.run(
            [str(self.repo / "scripts" / name), *args],
            env=self.env,
            text=True,
            capture_output=True,
        )

    def log_lines(self):
        return self.log_path.read_text().splitlines()

    def state(self):
        return json.loads(self.state_path.read_text())

    def fresh_install(self):
        result = self.run_script("install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.destination.is_dir())
        self.assertFalse(self.destination.is_symlink())
        return result

    def test_fresh_install_copies_allowlist_and_native_validates_stage(self):
        self.fresh_install()
        expected = set(PAYLOAD_FILES) | {".ep10ctl-owned", ".ep10ctl.sha256"}
        actual = set()
        for path in self.destination.rglob("*"):
            actual.add(path.relative_to(self.destination).as_posix())
        self.assertEqual(actual, expected | set(PAYLOAD_DIRS))
        self.assertEqual((self.destination / ".ep10ctl-owned").read_text(), "dev.ricardo.ep10-control owned payload v1\n")
        self.assertEqual((self.destination / "ep10ctl").stat().st_mode & 0o777, 0o755)
        for rel in PAYLOAD_FILES:
            if rel != "ep10ctl":
                self.assertEqual((self.destination / rel).stat().st_mode & 0o777, 0o644)
        self.assertTrue(any(line.startswith("validate ") and ".stage." in line for line in self.log_lines()))
        self.assertIn("rescan", self.log_lines())
        self.assertIn("enable " + PLUGIN_ID, self.log_lines())
        self.assertTrue(all("right" not in line for line in self.log_lines() if line.startswith("enable ")))

    def test_final_copied_service_layout_resolves_ep10ctl_without_bytecode(self):
        self.fresh_install()
        service = self.destination / "quickshell/plugin/Service.qml"
        executable = (service.parent / "../../ep10ctl").resolve()
        self.assertEqual(executable, (self.destination / "ep10ctl").resolve())
        result = subprocess.run([str(executable), "--help"], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(path.name == "__pycache__" for path in self.destination.rglob("__pycache__")))

    def test_unchanged_rerun_is_actual_noop(self):
        self.fresh_install()
        before = self.destination.stat().st_mtime_ns
        self.log_path.write_text("")
        result = self.run_script("install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no-op", result.stdout)
        self.assertEqual(self.log_lines(), ["validate " + str(self.repo)])
        self.assertEqual(self.destination.stat().st_mtime_ns, before)

    def test_upgrade_preserves_enabled_state_and_does_not_reposition(self):
        self.fresh_install()
        self.log_path.write_text("")
        (self.repo / "quickshell/DeviceBackend.qml").write_text(
            (self.repo / "quickshell/DeviceBackend.qml").read_text() + "// upgrade\n"
        )
        result = self.run_script("install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("rescan", self.log_lines())
        self.assertNotIn("enable " + PLUGIN_ID, self.log_lines())
        self.assertNotIn("disable " + PLUGIN_ID, self.log_lines())
        self.assertTrue(self.state()[0]["enabled"])
        self.assertIn("// upgrade", (self.destination / "quickshell/DeviceBackend.qml").read_text())

    def test_upgrade_preserves_disabled_state_without_enabling(self):
        self.fresh_install()
        self.state_path.write_text(json.dumps([{"id": PLUGIN_ID, "enabled": False}]))
        self.log_path.write_text("")
        (self.repo / "quickshell/DeviceBackend.qml").write_text(
            (self.repo / "quickshell/DeviceBackend.qml").read_text() + "// disabled upgrade\n"
        )
        result = self.run_script("install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("enable " + PLUGIN_ID, self.log_lines())
        self.assertNotIn("disable " + PLUGIN_ID, self.log_lines())
        self.assertFalse(self.state()[0]["enabled"])

    def test_disabled_to_enabled_upgrade_is_rejected_and_rolled_back(self):
        self.fresh_install()
        self.state_path.write_text(json.dumps([{"id": PLUGIN_ID, "enabled": False}]))
        old_contents = (self.destination / "quickshell/DeviceBackend.qml").read_text()
        (self.repo / "quickshell/DeviceBackend.qml").write_text(old_contents + "// rejected upgrade\n")
        self.env["MOCK_FORCE_ENABLED_ON_RESCAN"] = "1"
        self.log_path.write_text("")
        result = self.run_script("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.destination.is_dir())
        self.assertEqual((self.destination / "quickshell/DeviceBackend.qml").read_text(), old_contents)
        self.assertNotIn("enable " + PLUGIN_ID, self.log_lines())
        self.assertNotIn("disable " + PLUGIN_ID, self.log_lines())

    def test_enabled_to_disabled_upgrade_is_rejected_and_rolled_back(self):
        self.fresh_install()
        old_contents = (self.destination / "quickshell/DeviceBackend.qml").read_text()
        (self.repo / "quickshell/DeviceBackend.qml").write_text(old_contents + "// rejected enabled upgrade\n")
        self.env["MOCK_FORCE_DISABLED_ON_RESCAN"] = "1"
        self.log_path.write_text("")
        result = self.run_script("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.destination.is_dir())
        self.assertEqual((self.destination / "quickshell/DeviceBackend.qml").read_text(), old_contents)
        self.assertNotIn("enable " + PLUGIN_ID, self.log_lines())
        self.assertNotIn("disable " + PLUGIN_ID, self.log_lines())

    def test_uninstall_disables_then_quarantines_rescans_and_removes_owned_tree(self):
        self.fresh_install()
        self.log_path.write_text("")
        result = self.run_script("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.log_lines(), ["disable " + PLUGIN_ID, "rescan"])
        self.assertFalse((self.repo / "manifest.json").is_symlink())

    def test_uninstall_rescan_failure_leaves_quarantine(self):
        self.fresh_install()
        self.env["MOCK_RESCAN_FAIL"] = "1"
        result = self.run_script("uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.destination.exists())
        quarantine = list(self.destination.parent.glob(".dev.ricardo.ep10-control.uninstall.*"))
        self.assertEqual(len(quarantine), 1)
        self.assertTrue((quarantine[0] / ".ep10ctl.sha256").exists())

    def test_uninstall_refuses_newline_named_extra(self):
        self.fresh_install()
        extra = self.destination / "unexpected\nname"
        extra.write_text("do not remove")
        result = self.run_script("uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(extra.exists())

    def test_uninstall_refuses_extra_file(self):
        self.fresh_install()
        extra = self.destination / "unexpected"
        extra.write_text("do not remove")
        self.log_path.write_text("")
        result = self.run_script("uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(extra.exists())
        self.assertEqual(self.log_lines(), [])

    def test_uninstall_refuses_modified_file(self):
        self.fresh_install()
        (self.destination / "manifest.json").write_text("{}\n")
        self.log_path.write_text("")
        result = self.run_script("uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.destination.exists())
        self.assertEqual(self.log_lines(), [])

    def test_uninstall_refuses_symlinked_file(self):
        self.fresh_install()
        target = self.destination / "src/ep10/device.py"
        target.unlink()
        target.symlink_to(self.repo / "src/ep10/device.py")
        self.log_path.write_text("")
        result = self.run_script("uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(target.is_symlink())
        self.assertEqual(self.log_lines(), [])

    def test_failed_rescan_rolls_back_fresh_publish(self):
        self.env["MOCK_RESCAN_FAIL"] = "1"
        result = self.run_script("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.destination.exists())
        self.assertNotIn("enable " + PLUGIN_ID, self.log_lines())
        self.assertGreaterEqual(self.log_lines().count("rescan"), 2)
        self.assertTrue((self.repo / "manifest.json").exists())

    def test_install_refuses_symlinked_source_payload(self):
        source = self.repo / "src/ep10/device.py"
        source.unlink()
        source.symlink_to(ROOT / "src/ep10/device.py")
        result = self.run_script("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.destination.exists())

    def test_install_refuses_symlinked_destination(self):
        other = self.base / "other-plugin"
        other.mkdir()
        self.destination.parent.mkdir(parents=True)
        self.destination.symlink_to(other)
        result = self.run_script("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.destination.is_symlink())

    def test_catalog_collision_is_refused_before_mutation(self):
        self.catalog_path.write_text(json.dumps([{
            "id": PLUGIN_ID,
            "sourceDir": str(self.base / "other-plugin"),
        }]))
        result = self.run_script("install", "--dry-run")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.destination.exists())

    def test_foreign_duplicate_user_manifest_is_refused_before_mutation(self):
        foreign = self.home / ".config/omarchy/plugins/foreign-plugin"
        foreign.mkdir(parents=True)
        (foreign / "manifest.json").write_text(json.dumps({"id": PLUGIN_ID}))
        result = self.run_script("install", "--dry-run")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.destination.exists())

    def test_foreign_top_level_symlink_duplicate_is_refused_during_upgrade(self):
        self.fresh_install()
        foreign_target = self.base / "foreign-target"
        foreign_target.mkdir()
        (foreign_target / "manifest.json").write_text(json.dumps({"id": PLUGIN_ID}))
        foreign_link = self.destination.parent / "foreign-link"
        foreign_link.symlink_to(foreign_target, target_is_directory=True)
        old_contents = (self.destination / "quickshell/DeviceBackend.qml").read_text()
        self.log_path.write_text("")

        result = self.run_script("install")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.destination / "quickshell/DeviceBackend.qml").read_text(), old_contents)
        self.assertTrue(foreign_link.is_symlink())
        self.assertEqual(self.log_lines(), ["validate " + str(self.repo)])

    def test_quarantine_collision_leaves_enabled_payload_intact(self):
        self.fresh_install()
        self.log_path.write_text("")
        wrapper = (
            'mkdir -p "$HOME/.config/omarchy/plugins/.dev.ricardo.ep10-control.uninstall.$$"; '
            'exec "$1"'
        )
        result = subprocess.run(
            ["bash", "-c", wrapper, "collision-wrapper", str(self.repo / "scripts/uninstall")],
            env=self.env,
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.destination.is_dir())
        self.assertFalse(self.destination.is_symlink())
        self.assertTrue(self.state()[0]["enabled"])
        self.assertNotIn("disable " + PLUGIN_ID, self.log_lines())
        self.assertNotIn("rescan", self.log_lines())


if __name__ == "__main__":
    unittest.main()
