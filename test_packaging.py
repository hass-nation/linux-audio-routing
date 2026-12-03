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
TRAY_WORKFLOW = ROOT / ".github/workflows/plasma-tray.yml"
# Paths whose changes must start the tray workflow, so a broken package or test
# script is caught on the pull request instead of after it reaches main.
TRAY_PATHS = ("packaging/**", "tests/plasma_tray.py", "tests/start_plasma.sh")


def trigger_paths(text, event):
    """Return the path entries of one `on:` block, without needing a YAML parser."""
    lines = text.splitlines()
    start = next(index for index, line in enumerate(lines) if line.rstrip() == "on:")
    end = next(index for index in range(start + 1, len(lines))
               if lines[index] and not lines[index].startswith(" "))
    section = lines[start:end]
    header = f"  {event}:"
    if header not in section:
        return []
    paths = []
    for line in section[section.index(header) + 1:]:
        if line and not line.startswith("    "):
            break
        if line.strip().startswith("- "):
            paths.append(line.strip()[2:].strip("'\""))
    return paths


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

    def test_the_tray_workflow_starts_for_packaging_and_test_changes(self):
        text = TRAY_WORKFLOW.read_text()
        for event in ("push", "pull_request"):
            paths = trigger_paths(text, event)
            with self.subTest(event=event):
                self.assertTrue(paths, f"the workflow has no paths for {event}")
            for path in TRAY_PATHS:
                with self.subTest(event=event, path=path):
                    self.assertIn(path, paths)
            with self.subTest(event=event, path=".github/workflows/"):
                self.assertTrue(any(entry.startswith(".github/workflows/") for entry in paths),
                                f"{event} does not watch the workflow files: {paths}")
