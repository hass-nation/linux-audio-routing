"""The RPM and the source tarball must carry every module the mixer imports."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
MODULES = ("graph_watch.py", "mixer.py", "mixer_audio.py", "presets.py", "routing.py")
LISTINGS = (
    ROOT / "packaging/linux-audio-routing.spec",
    ROOT / ".github/workflows/plasma-tray.yml",
    ROOT / ".github/workflows/fedora-release.yml",
)


class PackagingTests(unittest.TestCase):
    def test_every_module_exists(self):
        for module in MODULES:
            with self.subTest(module=module):
                self.assertTrue((ROOT / module).is_file(), module)

    def test_rpm_and_tarball_lists_include_every_module(self):
        for listing in LISTINGS:
            text = listing.read_text()
            for module in MODULES:
                with self.subTest(listing=listing.name, module=module):
                    self.assertIn(module, text)
