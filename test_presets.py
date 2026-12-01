from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import presets
import routing


class PresetTests(unittest.TestCase):
    def setUp(self):
        self.browser = presets.Assignment("application.name:Browser", "Browser", "node.name:headset", "Headset")

    def test_persistence_rename_and_duplicate_guard(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "audio" / "presets.json"
            store = presets.PresetStore(path)
            original = presets.Preset("Headphones", (self.browser,))
            renamed = presets.Preset("Headset", (self.browser,))
            self.assertEqual(store.load(), [])
            store.save(original)
            with self.assertRaisesRegex(routing.RoutingError, "already exists"):
                store.save(presets.Preset("headphones", (self.browser,)))
            store.save(renamed, original)
            self.assertEqual(presets.PresetStore(path).load(), [renamed])
            with self.assertRaisesRegex(routing.RoutingError, "changed on disk"):
                store.save(renamed, original)

    def test_invalid_storage_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "presets.json"
            path.write_text("invalid file", encoding="utf-8")
            with self.assertRaisesRegex(routing.RoutingError, "Could not read saved presets"):
                presets.PresetStore(path).save(presets.Preset("Headphones", (self.browser,)))
            self.assertEqual(path.read_text(encoding="utf-8"), "invalid file")

    def test_applies_all_matching_streams_and_continues_after_failure(self):
        first = routing.Node(1, 100, routing.PLAYBACK, "Browser", self.browser.app_key)
        second = routing.Node(2, 101, routing.PLAYBACK, "Browser", self.browser.app_key)
        game = routing.Node(3, 102, routing.PLAYBACK, "Game", "application.name:Game")
        headset = routing.Node(4, 200, routing.SINK, "Headset", self.browser.output_key)
        graph = routing.Graph({node.id: node for node in (first, second, game, headset)}, {})
        entries = (
            self.browser,
            presets.Assignment("application.name:Game", "Game", "node.name:missing", "Speakers"),
            presets.Assignment("application.name:Closed", "Closed", self.browser.output_key, "Headset"),
        )
        with patch.object(routing, "read_graph", return_value=graph), patch.object(
            presets.mixer_audio, "move", side_effect=[routing.RoutingError("stream disappeared"), ""]
        ) as move:
            report = presets.apply(presets.Preset("Work", entries))
        self.assertEqual([call.args for call in move.call_args_list], [(first, headset), (second, headset)])
        for message in ("1/2 streams", "stream disappeared", "output disconnected", "no active playback"):
            self.assertIn(message, report)
