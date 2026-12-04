"""Packaging and CI checks: every module ships, and tray changes are tested."""

import pathlib
import re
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


def event_block(text, event):
    """Return the lines of one event under the top-level `on:` key.

    The text is kept as written, so an inline list, a comment or a sequence
    indented to the key's own column read the same as the more common layout.
    Comment lines are dropped, so a disabled entry cannot satisfy the check.
    """
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines)
                  if re.fullmatch(r"\s*['\"]?on['\"]?:\s*(#.*)?", line)), None)
    if start is None:
        return ""
    block, current, indent = [], None, None
    for line in lines[start + 1:]:
        if line and not line[0].isspace() and not line.lstrip().startswith("#"):
            break
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lead = len(line) - len(line.lstrip())
        if indent is None:
            indent = lead
        header = re.fullmatch(r"\s*['\"]?([\w-]+)['\"]?:\s*(?:#.*)?", line)
        if lead == indent and header:
            current = header.group(1)
        elif current == event:
            block.append(line)
    return "\n".join(block)


def paths_listed(block):
    """The path entries of a `paths:` block sequence or inline list."""
    entries = set(re.findall(r"^\s*-\s*['\"]?([^'\"#\s]+)['\"]?", block, re.M))
    for inline in re.findall(r"paths:\s*\[([^\]]*)\]", block):
        entries.update(part.strip().strip("'\"")
                       for part in inline.split(",") if part.strip())
    return entries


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
            block = event_block(text, event)
            with self.subTest(event=event):
                self.assertTrue(block, f"the workflow has no `{event}:` block")
                self.assertRegex(block, r"(?m)^\s*paths:",
                                 f"`{event}` has no `paths:` filter")
                self.assertNotRegex(block, r"(?m)^\s*paths-ignore:",
                                    f"`{event}` ignores paths instead of filtering them")
            entries = paths_listed(block)
            for path in expected:
                with self.subTest(event=event, path=path):
                    self.assertIn(path, entries, f"`{event}` does not list {path}")
