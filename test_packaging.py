"""The RPM and the source tarball must carry every module the mixer imports."""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
MODULES = ("graph_watch.py", "mixer.py", "mixer_audio.py", "presets.py", "routing.py")
TRAY_WORKFLOW = ROOT / ".github/workflows/plasma-tray.yml"
LISTINGS = (
    ROOT / "packaging/linux-audio-routing.spec",
    TRAY_WORKFLOW,
    ROOT / ".github/workflows/fedora-release.yml",
)
# Paths whose changes must start the tray workflow, so a broken package or test
# script is caught on the pull request instead of after it reaches main. A push
# only needs this workflow file; a pull request is checked for any workflow.
TRAY_PATHS = {
    "push": (".github/workflows/plasma-tray.yml", "tests/plasma_tray.py",
             "tests/start_plasma.sh", "packaging/**"),
    "pull_request": (".github/workflows/**", "tests/plasma_tray.py",
                     "tests/start_plasma.sh", "packaging/**"),
}


def key_of(line):
    """Return the mapping key of a `key:` or `key: value` line, quoted or not."""
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", "- ")):
        return None
    name, separator, _ = stripped.partition(":")
    return name.strip().strip("'\"") if separator else None


def nested(lines, header, indent):
    """Return the lines below a header, stopping at the next sibling or parent."""
    block = []
    for line in lines[header + 1:]:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and len(line) - len(line.lstrip()) <= indent:
            break
        block.append(line)
    return block


def trigger_paths(text, event):
    """Return the `paths:` entries of one `on:` event, without a YAML parser.

    None means the event has no `paths:` filter. `paths-ignore:` or no filter at
    all would change when the workflow runs, so callers must not accept it.
    """
    lines = text.splitlines()
    on_index = next((index for index, line in enumerate(lines) if key_of(line) == "on"), None)
    if on_index is None:
        return None
    events = nested(lines, on_index, 0)
    header = next((index for index, line in enumerate(events) if key_of(line) == event), None)
    if header is None:
        return None
    block = nested(events, header, 2)
    key = next((index for index, line in enumerate(block) if key_of(line) == "paths"), None)
    if key is None:
        return None
    inline = block[key].strip().partition(":")[2].strip()
    if inline:
        return [entry.strip().strip("'\"") for entry in inline.strip("[]").split(",") if entry.strip()]
    return [line.strip()[2:].strip("'\"") for line in nested(block, key, 4)
            if line.strip().startswith("- ")]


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
        for event, expected in TRAY_PATHS.items():
            paths = trigger_paths(text, event)
            self.assertIsNotNone(paths, f"the workflow has no `paths:` filter for {event}")
            for path in expected:
                with self.subTest(event=event, path=path):
                    self.assertIn(path, paths)
