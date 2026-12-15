"""No Apple binaries run here: mock only system boundaries; inspect real inert bundles."""

import hashlib
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import rocket_open_dmg as dmg


def inert_app(folder, name, cpu=0x0100000C):
    contents = folder / name / "Contents"
    program = contents / "MacOS" / "Demo"
    program.parent.mkdir(parents=True)
    program.write_bytes(struct.pack("<8I", 0xFEEDFACF, cpu, 0, 2, 0, 0, 0, 0))
    program.chmod(0o755)
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundlePackageType": "APPL", "CFBundleIdentifier": "org.example.Demo",
        "CFBundleExecutable": "Demo",
    }))


class Host(unittest.TestCase):
    def test_non_mac_does_not_touch_image_or_launch(self):
        with (patch.object(dmg, "_image") as read, patch.object(dmg, "_tool") as tool,
              patch.object(dmg, "capabilities", return_value={"os": "linux"}),
              patch.object(dmg, "run_native") as launch):
            result = dmg.open_dmg("file.dmg", trusted=True, app="Demo.app")
            self.assertEqual(result["reason"], "mac_host_required")
            self.assertFalse(result["launched"])
            read.assert_not_called()
            tool.assert_not_called()
            launch.assert_not_called()


@unittest.skipUnless(os.name == "posix", "uses POSIX file checks")
class MacContract(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.image = self.root / "My File.DMG"
        self.image.write_bytes(b"inert test image")
        self.digest = hashlib.sha256(self.image.read_bytes()).hexdigest()
        self.volume = self.root / "Mount"
        self.volume.mkdir()
        self.tool = self.mock(dmg.subprocess, "run")
        self.mock(dmg.tempfile, "mkdtemp").return_value = str(self.volume)
        self.mock(dmg, "capabilities").return_value = {"os": "macos", "arch": "arm64"}
        self.mounted = self.mock(dmg.os.path, "ismount")
        self.mounted.return_value = True
        self.flags = self.mock(dmg.os, "statvfs").return_value
        self.flags.f_flag = os.ST_RDONLY
        self.launch = self.mock(dmg, "run_native")
        self.launch.return_value = {"status": "exited", "exit_code": 0}
        self.rmdir = self.mock(Path, "rmdir")
        self.addCleanup(self.check_detach)

    def mock(self, obj, name):
        p = patch.object(obj, name)
        self.addCleanup(p.stop)
        return p.start()

    def check_detach(self):
        if self.tool.called and self.mounted.return_value:
            cmd = self.tool.call_args.args[0]
            self.assertEqual(cmd, ("/usr/bin/hdiutil", "detach", str(self.volume)))

    def open(self, **kw):
        options = {"trusted": True, "app": "My App.app", "expected_sha256": self.digest}
        return dmg.open_dmg(self.image, **{**options, **kw})

    def test_inspect_only_valid_top_level_apps(self):
        inert_app(self.volume, "My App.app")
        inert_app(self.volume, "Another.app")
        inert_app(self.volume, ".Hidden.app")
        inert_app(self.volume / "Nested", "Other.app")
        (self.volume / "Installer.pkg").touch()
        (self.volume / "Empty.app").mkdir()
        (self.volume / "Link.app").symlink_to("My App.app")
        result = dmg.open_dmg(self.image, trusted=True)
        self.assertEqual(result["status"], "inspected")
        self.assertEqual(result["sha256"], self.digest)
        self.assertEqual([item["name"] for item in result["apps"]], ["Another.app", "My App.app"])
        self.launch.assert_not_called()
        mount = self.tool.call_args_list[0]
        self.assertEqual(mount.args[0], ("/usr/bin/hdiutil", "attach", "-readonly",
                                          "-nobrowse", "-noautoopen", "-mountpoint",
                                          str(self.volume), str(self.image)))
        self.assertEqual(mount.kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(mount.kwargs["check"])
        self.assertGreater(mount.kwargs["timeout"], 0)

    def test_no_trust_no_digest_or_invalid_limit(self):
        for kw, reason in (({"trusted": 1}, "trust_required"), ({"trusted": False}, "trust_required"),
                           ({"expected_sha256": None}, "inspection_required"),
                           ({"timeout_s": float("nan")}, "invalid_limits")):
            self.assertEqual(self.open(**kw)["reason"], reason)
        self.tool.assert_not_called()
        self.launch.assert_not_called()

    def test_no_symlink_or_changed_image(self):
        link = self.root / "Link.dmg"
        link.symlink_to(self.image)
        self.assertEqual(dmg.open_dmg(link)["reason"], "regular_dmg_required")
        self.image.write_bytes(b"replacement")
        self.assertEqual(self.open()["reason"], "image_changed")
        self.tool.assert_not_called()
        self.launch.assert_not_called()

    def test_pkg_is_not_an_app(self):
        (self.volume / "Installer.pkg").touch()
        self.assertEqual(dmg.open_dmg(self.image)["reason"], "no_supported_app")
        self.launch.assert_not_called()

    def test_exact_visible_choice_only(self):
        inert_app(self.volume, "My App.app")
        for app in ("../My App.app", "my app.app", "Installer.pkg", "/tmp/My App.app"):
            self.assertEqual(self.open(app=app)["reason"], "select_listed_app")
        self.launch.assert_not_called()

    def test_verify_before_launch(self):
        inert_app(self.volume, "My App.app")
        inert_app(self.volume, "Another.app")
        result = self.open(timeout_s=22)
        self.assertEqual(result["status"], "opened")
        self.assertFalse(result["window_verified"])
        self.assertFalse(result["cleanup_required"])
        bundle = str(self.volume / "My App.app")
        self.assertEqual(self.tool.call_args_list[1].args[0],
                         ("/usr/bin/codesign", "--verify", "--deep", "--strict", bundle))
        self.assertEqual(self.tool.call_args_list[2].args[0],
                         ("/usr/sbin/spctl", "--assess", "--type", "execute", bundle))
        self.launch.assert_called_once_with(["/usr/bin/open", "-n", "-W", bundle],
                                            target_os="macos", trusted=True, timeout_s=22, log_bytes=0)

    def test_no_wrong_architecture(self):
        inert_app(self.volume, "My App.app", cpu=0x01000007)
        self.assertEqual(self.open()["reason"], "arch_mismatch")
        self.launch.assert_not_called()

    def test_never_detach_unowned_mount_on_failure(self):
        self.mounted.return_value = False
        self.tool.side_effect = subprocess.TimeoutExpired("attach", 60)
        self.assertEqual(self.open()["reason"], "attach_failed")
        self.assertEqual(self.tool.call_count, 1)
        self.rmdir.assert_called_once()
        self.launch.assert_not_called()

    def test_no_writable_mount(self):
        self.flags.f_flag = 0
        self.assertEqual(self.open()["reason"], "readonly_mount_required")
        self.launch.assert_not_called()

    def test_system_refusals_always_detach_and_do_not_launch(self):
        inert_app(self.volume, "My App.app")
        for step, reason in enumerate(("attach_failed", "invalid_signature", "macos_policy_rejected")):
            self.tool.side_effect = [None] * step + [subprocess.CalledProcessError(1, "test"), None]
            self.assertEqual(self.open()["reason"], reason)
            self.check_detach()
        self.launch.assert_not_called()

    def test_detect_change_during_assessment(self):
        inert_app(self.volume, "My App.app")

        def change(args, **kwargs):
            if args[0] == "/usr/sbin/spctl":
                self.image.write_bytes(b"swapped image")

        self.tool.side_effect = change
        self.assertEqual(self.open()["reason"], "image_changed")
        self.launch.assert_not_called()

    def test_timeout_does_not_claim_or_force_close_a_gui(self):
        inert_app(self.volume, "My App.app")
        self.launch.return_value = {"status": "timed_out", "exit_code": -9}
        self.tool.side_effect = [None, None, None, subprocess.TimeoutExpired("detach", 60)]
        result = self.open()
        self.assertEqual(result["status"], "timed_out")
        self.assertIsNone(result["launched"])
        self.assertTrue(result["cleanup_required"])
        self.rmdir.assert_not_called()

    def test_open_failure_is_not_success(self):
        inert_app(self.volume, "My App.app")
        self.launch.return_value = {"status": "exited", "exit_code": 1}
        self.assertEqual(self.open()["status"], "launch_error")

    def test_busy_image_never_offered(self):
        inert_app(self.volume, "My App.app")
        self.tool.side_effect = [None, subprocess.CalledProcessError(1, "detach")]
        result = dmg.open_dmg(self.image)
        self.assertEqual(result["status"], "refused")
        self.assertTrue(result["cleanup_required"])
        self.rmdir.assert_not_called()


if __name__ == "__main__":
    unittest.main()
